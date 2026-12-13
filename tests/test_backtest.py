import tempfile
import unittest
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from backtest import (Bar, EMA, RSI, bracket_exit, compile_rules, load_bars, metrics,
                      next_quantity, replay, unique, validate)

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / 'examples/rules.txt').read_text(encoding='utf-8')


class CompilerTests(unittest.TestCase):
    def test_explicit_spec(self):
        r = compile_rules(TEXT)
        self.assertEqual((r.bar_minutes, r.ema_fast, r.ema_mid, r.ema_slow), (15, 9, 21, 50))
        self.assertEqual(r.min_ema_spread_pct, 0.15)
        self.assertEqual(r, validate(asdict(r)))

    def test_missing_and_vague_rejected(self):
        with self.assertRaisesRegex(ValueError, 'max_drawdown_pct'):
            compile_rules(TEXT.replace('max_drawdown_pct = 5', ''))
        with self.assertRaisesRegex(ValueError, 'Line 1'):
            compile_rules('Use EMA and RSI to buy pullbacks.')

    def test_unsafe_or_ambiguous_parameters_rejected(self):
        for old, new in [('ema_fast = 9', 'ema_fast = 21'), ('08:00', '08:01'),
                         ('stop_pct = 0.6', 'stop_pct = 100'), ('risk_pct = 0.5', 'risk_pct = NaN')]:
            with self.subTest(new=new), self.assertRaises(ValueError):
                compile_rules(TEXT.replace(old, new))
        with self.assertRaises(ValueError):
            compile_rules(TEXT + '\nema_fast = 8')
        with self.assertRaisesRegex(ValueError, 'Duplicate key'):
            unique([('ema_fast', 9), ('ema_fast', 10)])


class BacktestTests(unittest.TestCase):
    def setUp(self):
        self.rules = compile_rules(TEXT)

    def test_metrics_from_hand_worked_curve(self):
        vals = [90, 130, 100, 120]
        equity = [{'equity': x} for x in vals]
        data = [{'net_pnl': p} for p in [30, -10, -20, 20, 0]]
        m = metrics(data, equity, 100)
        self.assertEqual((m['trade_count'], m['wins'], m['losses'], m['flat_trades']), (5, 2, 2, 1))
        self.assertEqual(m['win_rate_pct'], 40)
        self.assertEqual(m['average_win'], 25)
        self.assertEqual(m['average_loss'], -15)
        self.assertAlmostEqual(m['profit_factor'], 50 / 30)
        self.assertAlmostEqual(m['max_drawdown_pct'], 100 * 30 / 130)
        self.assertEqual(m['ending_equity'], 120)

    def test_empty_or_no_loss_metrics(self):
        self.assertIsNone(metrics([], [], 100)['win_rate_pct'])
        self.assertIsNone(metrics([{'net_pnl': 5}], [], 100)['profit_factor'])
        self.assertEqual(metrics([{'net_pnl': -5}], [], 100)['profit_factor'], 0)

    def test_indicator_math(self):
        ema, rsi = EMA(2), RSI(2)
        self.assertIsNone(ema.push(10))
        self.assertEqual(ema.push(12), 11)
        self.assertEqual(ema.push(14), 13)
        self.assertEqual([rsi.push(x) for x in (10, 12, 10)], [None, None, 50])
        self.assertAlmostEqual(rsi.push(13), 80)

    def test_stop_first_and_gap(self):
        ts = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(bracket_exit(Bar(ts, 100, 110, 90, 104, 10), 96, 105), (96, 'stop_first'))
        self.assertEqual(bracket_exit(Bar(ts, 90, 110, 90, 104, 10), 96, 105), (90, 'stop_gap'))
        self.assertEqual(bracket_exit(Bar(ts, 107, 110, 90, 104, 10), 96, 105), (107, 'target_gap'))

    def test_quantity_risk_includes_fees(self):
        r = validate(asdict(self.rules) | {'position_cap_pct': 100, 'risk_pct': 0.05})
        qty = next_quantity(10000, 100, r)
        stop = 100 * (1 - r.stop_pct / 100)
        fee = r.fee_bps / 10000
        loss = qty * (100 * (1 + fee) - stop * (1 - fee))
        self.assertAlmostEqual(loss, 5)

    def test_csv_checks_symbol_grid_and_ohlc(self):
        samples = ['2026-01-01T09:00:00Z,WRONG,10,11,9,10,1',
                   '2026-01-01T09:01:00Z,SYNTH,10,11,9,10,1',
                   '2026-01-01T09:00:00Z,SYNTH,10,8,9,10,1']
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'data.csv'
            for row in samples:
                p.write_text('timestamp,symbol,open,high,low,close,volume\n' + row, encoding='utf-8')
                with self.subTest(row=row), self.assertRaisesRegex(ValueError, 'CSV line 2'):
                    load_bars(p, self.rules)

    def test_replay_reconciles_curve_and_closed_pnl(self):
        bars = load_bars(ROOT / 'examples/synthetic.csv', self.rules)
        result = replay(self.rules, bars)
        curve, trades, m = result['equity_curve'], result['trades'], result['metrics']
        self.assertEqual(len(curve), len(bars))
        self.assertGreater(m['wins'], 0)
        self.assertGreater(m['losses'], 0)
        self.assertAlmostEqual(m['ending_equity'], m['starting_equity'] + sum(t['net_pnl'] for t in trades))
        for trade in trades:
            entry = next(i for i, p in enumerate(curve) if p['bar'] == trade['entry_bar'])
            self.assertEqual(curve[entry - 1]['decision'], 'entry_signaled')
            self.assertEqual(trade['entry'], bars[entry].open)
            self.assertTrue(8 <= bars[entry].ts.hour < 20)
        shorter = replay(self.rules, bars[:160])
        self.assertEqual(curve[:159], shorter['equity_curve'][:159])

    def test_drawdown_halt_and_sideways_filter(self):
        rs = validate(asdict(self.rules) | {'max_drawdown_pct': 0.01})
        bars = load_bars(ROOT / 'examples/synthetic.csv', self.rules)
        halted = replay(rs, bars)['equity_curve']
        after = next(i for i, p in enumerate(halted) if p['new_entries_halted'])
        self.assertTrue(all(x['new_entries_halted'] for x in halted[after:]))
        self.assertFalse(any(x['decision'] == 'entry_signaled' for x in halted[after:]))
        rs = validate(asdict(self.rules) | {'min_ema_spread_pct': 100})
        self.assertEqual(replay(rs, bars)['metrics']['trade_count'], 0)


if __name__ == '__main__':
    unittest.main()
