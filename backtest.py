"""Compile explicit trend-pullback rules and replay local OHLCV data."""
import argparse
import csv
import json
import math
import re
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean


@dataclass(frozen=True)
class Rules:
    symbol: str
    bar_minutes: int
    ema_fast: int
    ema_mid: int
    ema_slow: int
    rsi_period: int
    rsi_min: float
    rsi_max: float
    min_ema_spread_pct: float
    session_start_utc: str
    session_end_utc: str
    stop_pct: float
    target_pct: float
    risk_pct: float
    position_cap_pct: float
    fee_bps: float
    starting_cash: float
    max_drawdown_pct: float


INT_KEYS = {'bar_minutes', 'ema_fast', 'ema_mid', 'ema_slow', 'rsi_period'}
TEXT_KEYS = {'symbol', 'session_start_utc', 'session_end_utc'}
KEYS = {f.name for f in fields(Rules)}

POLICY = {
    'entry': ['ema_fast > ema_mid > ema_slow',
              '100 * (ema_fast - ema_slow) / ema_slow >= min_ema_spread_pct',
              'previous_close <= previous_ema_fast', 'close > ema_fast',
              'rsi_min <= rsi <= rsi_max', 'previous and signal bars are contiguous',
              'signal close is inside the UTC session', 'no open position or drawdown halt'],
    'entry_fill': 'next contiguous bar open, inside the UTC session; otherwise cancel',
    'trend_exit': 'ema_fast <= ema_mid or close < ema_slow; fill next available open',
    'protective_exit': 'entry-based stop and target; gap fills at open; stop wins if both touched',
    'size': 'minimum of risk budget divided by fee-adjusted stop distance, cap notional divided by price, and cash divided by fee-adjusted price',
    'drawdown': 'halt new entries for the rest of the dataset once bar-close drawdown reaches threshold',
    'expiry': 'close any final open position at the final close',
    'model': 'single long position; fractional units; symmetric proportional fee; no other costs',
}


def compiled(rules):
    return {'version': 1, 'parameters': asdict(rules), 'policy': POLICY}


def read_compiled(obj):
    if (not isinstance(obj, dict) or set(obj) != {'version', 'parameters', 'policy'} or
            type(obj['version']) is not int or obj['version'] != 1 or obj['policy'] != POLICY):
        raise ValueError('Expected version 1 and its fixed policy; edit parameters only')
    return validate(obj['parameters'])


def minute(text):
    if not isinstance(text, str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', text):
        raise ValueError('Session times must be UTC HH:MM (00:00 through 23:59)')
    h, m = map(int, text.split(':'))
    return h * 60 + m


def validate(obj):
    if not isinstance(obj, dict) or set(obj) != KEYS:
        have = set(obj) if isinstance(obj, dict) else set()
        raise ValueError(f'Missing: {sorted(KEYS - have)}; unknown: {sorted(have - KEYS)}')
    for k, v in obj.items():
        if k in INT_KEYS and (type(v) is not int or not 1 <= v <= 1000):
            raise ValueError(f'{k}: expected an integer from 1 to 1000')
        if k in KEYS - INT_KEYS - TEXT_KEYS:
            if type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1e12:
                raise ValueError(f'{k}: expected a finite nonnegative number up to 1e12')
    r = Rules(**obj)
    if not isinstance(r.symbol, str) or not re.fullmatch(r'[A-Z0-9][A-Z0-9/_.-]{0,30}', r.symbol):
        raise ValueError('symbol: use an explicit uppercase identifier')
    if not 2 <= r.ema_fast < r.ema_mid < r.ema_slow or r.rsi_period < 2:
        raise ValueError('Use 2 <= fast < mid < slow and RSI period >= 2')
    if not 0 <= r.rsi_min <= r.rsi_max <= 100:
        raise ValueError('RSI range must be ordered and within 0 to 100')
    a, b = minute(r.session_start_utc), minute(r.session_end_utc)
    if 1440 % r.bar_minutes or not a < b or a % r.bar_minutes or b % r.bar_minutes:
        raise ValueError('Session must be same-day, aligned to a bar interval that divides 24 hours')
    if not 0 < r.stop_pct < 100 or not 0 < r.target_pct <= 1000:
        raise ValueError('Stop must be in (0,100); target in (0,1000]')
    if not all(0 < k <= 100 for k in (r.risk_pct, r.position_cap_pct, r.max_drawdown_pct)):
        raise ValueError('Risk, cap and drawdown must each be in (0,100]')
    if not (r.starting_cash > 0 and r.fee_bps < 10000 and 0 < r.min_ema_spread_pct <= 100):
        raise ValueError('Require positive cash and spread, and a fee smaller than 10000 bps')
    return r


def compile_rules(text):
    obj = {}
    for n, line in enumerate(text.splitlines(), 1):
        line = line.partition('#')[0].strip()
        if not line:
            continue
        k, eq, value = (part.strip() for part in line.partition('='))
        if not eq or k not in KEYS or k in obj or not value:
            raise ValueError(f'Line {n}: use one known, unique key = value; see examples/rules.txt')
        if k in TEXT_KEYS:
            obj[k] = value
        elif re.fullmatch(r'[0-9]{1,13}(?:\.[0-9]{1,10})?', value):
            if k in INT_KEYS and '.' in value:
                raise ValueError(f'Line {n}: {k} must be an integer')
            obj[k] = int(value) if k in INT_KEYS else float(value)
        else:
            raise ValueError(f'Line {n}: {k} must be a decimal number without a unit suffix')
    return validate(obj)


def unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f'Duplicate key: {k}')
        obj[k] = v
    return obj


@dataclass(frozen=True)
class Bar:
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


def load_bars(path, rules):
    with path.open(newline='', encoding='utf-8-sig') as f:
        reader = csv.reader(f, strict=True)
        if next(reader, None) != ['timestamp', 'symbol', 'open', 'high', 'low', 'close', 'volume']:
            raise ValueError('Wrong CSV header; see examples/synthetic.csv')
        result = []
        for i, row in enumerate(reader, 2):
            try:
                stamp, symbol, *raw = row
                if symbol != rules.symbol:
                    raise ValueError('symbol does not match reviewed rules')
                ts = datetime.fromisoformat(stamp[:-1] + '+00:00' if stamp.endswith('Z') else stamp)
                if ts.utcoffset() is None:
                    raise ValueError('timestamp must have a timezone')
                ts = ts.astimezone(timezone.utc)
                if (ts.hour * 60 + ts.minute) % rules.bar_minutes or ts.second or ts.microsecond:
                    raise ValueError('timestamp is not a UTC bar-open time on the configured grid')
                if result and ts <= result[-1].ts:
                    raise ValueError('timestamps must strictly increase')
                o, h, l, c, v = map(float, raw)
                if not (all(math.isfinite(x) for x in (o, h, l, c, v)) and
                        1e-8 <= l <= min(o, c) <= max(o, c) <= h <= 1e12 and 0 <= v <= 1e12):
                    raise ValueError('invalid OHLCV bounds')
            except (ValueError, OverflowError) as e:
                raise ValueError(f'CSV line {i}: {e}') from e
            result.append(Bar(ts, o, h, l, c, v))
    if not result:
        raise ValueError('No price bars')
    return result


class EMA:
    def __init__(self, n):
        self.n, self.seed, self.value = n, [], None

    def push(self, close):
        if self.value is None:
            self.seed.append(close)
            if len(self.seed) == self.n:
                self.value = mean(self.seed)
        else:
            self.value += 2 * (close - self.value) / (self.n + 1)
        return self.value


class RSI:
    def __init__(self, n):
        self.n, self.last, self.count, self.up, self.down = n, None, 0, 0.0, 0.0

    def push(self, close):
        result = None
        if self.last is not None:
            change = close - self.last
            gain, loss = max(0, change), max(0, -change)
            self.count += 1
            if self.count <= self.n:
                self.up += gain / self.n
                self.down += loss / self.n
            else:
                self.up += (gain - self.up) / self.n
                self.down += (loss - self.down) / self.n
            if self.count >= self.n:
                result = 50 if self.up == self.down == 0 else 100 * self.up / (self.up + self.down)
        self.last = close
        return result


def metrics(trades, curve, start):
    profits = [t['net_pnl'] for t in trades]
    wins, losses = [p for p in profits if p > 0], [p for p in profits if p < 0]
    peak, dd = start, 0.0
    for point in curve:
        value = point['equity']
        peak = max(peak, value)
        dd = max(dd, 100 * (peak - value) / peak)
    return dict(trade_count=len(trades), wins=len(wins), losses=len(losses),
                flat_trades=len(trades) - len(wins) - len(losses),
                win_rate_pct=(100 * len(wins) / len(trades) if trades else None),
                average_win=mean(wins) if wins else None,
                average_loss=mean(losses) if losses else None,
                profit_factor=sum(wins) / -sum(losses) if losses else None,
                max_drawdown_pct=dd, starting_equity=start,
                ending_equity=curve[-1]['equity'] if curve else start)


def bracket_exit(bar, stop, target):
    if bar.open <= stop:
        return bar.open, 'stop_gap'
    if bar.open >= target:
        return bar.open, 'target_gap'
    if bar.low <= stop:
        return stop, 'stop_first' if bar.high >= target else 'stop'
    if bar.high >= target:
        return target, 'target'
    return None


def next_quantity(cash, price, r):
    fee, distance = r.fee_bps / 10000, r.stop_pct / 100
    # Entry fee plus estimated exit fee at the planned stop are part of the risk budget.
    risk_per_unit = price * (distance + fee * (2 - distance))
    return min(cash * r.risk_pct / 100 / risk_per_unit,
               cash * r.position_cap_pct / 100 / price, cash / (price * (1 + fee)))


def replay(r, bars):
    fee = r.fee_bps / 10000
    cash, peak, position, pending, halted = r.starting_cash, r.starting_cash, None, None, False
    curve, trades = [], []
    fast, mid, slow, rsi = EMA(r.ema_fast), EMA(r.ema_mid), EMA(r.ema_slow), RSI(r.rsi_period)
    a, b = minute(r.session_start_utc), minute(r.session_end_utc)
    prior = None

    def sell(price, reason, bar):
        nonlocal cash, position
        qty, entry, cost, stamp = position
        proceeds = qty * price * (1 - fee)
        cash += proceeds
        trades.append(dict(entry_bar=stamp, exit_bar=bar.ts.isoformat(), entry=entry, exit=price,
                           quantity=qty, exit_reason=reason, net_pnl=proceeds - cost))
        position = None

    for i, bar in enumerate(bars):
        decision, exit_this_bar = 'no_entry', False
        t = bar.ts.hour * 60 + bar.ts.minute
        contiguous = i > 0 and (bar.ts - bars[i - 1].ts).total_seconds() == 60 * r.bar_minutes
        if pending == 'sell' and position:
            sell(bar.open, 'trend_exit', bar)
            exit_this_bar = True
            decision = 'exited'
        elif pending == 'buy' and not halted and contiguous and a <= t < b:
            qty = next_quantity(cash, bar.open, r)
            cost = min(cash, qty * bar.open * (1 + fee))
            cash -= cost
            position = (qty, bar.open, cost, bar.ts.isoformat())
            decision = 'entered'
        elif pending == 'buy':
            decision = 'entry_expired'
        pending = None
        if position:
            _, entry, _, _ = position
            hit = bracket_exit(bar, entry * (1 - r.stop_pct / 100), entry * (1 + r.target_pct / 100))
            if hit:
                sell(*hit, bar)
                exit_this_bar = True
                decision = 'exited'
        f, m, s, osc = fast.push(bar.close), mid.push(bar.close), slow.push(bar.close), rsi.push(bar.close)
        if position and (f <= m or bar.close < s):
            pending = 'sell'
        if i == len(bars) - 1 and position:
            sell(bar.close, 'end_of_data', bar)
            exit_this_bar = True
            decision, pending = 'end_of_data', None
        equity = cash + (position[0] * bar.close if position else 0)
        peak = max(peak, equity)
        halted = halted or 100 * (peak - equity) / peak >= r.max_drawdown_pct
        ready = all(value is not None for value in (f, m, s, osc))
        if not position and not exit_this_bar and ready and not halted and i < len(bars) - 1:
            if a <= t and t + r.bar_minutes < b and prior and contiguous:
                previous_close, previous_f = prior
                if (f > m > s and 100 * (f - s) / s >= r.min_ema_spread_pct and
                        previous_close <= previous_f and bar.close > f and r.rsi_min <= osc <= r.rsi_max):
                    pending, decision = 'buy', 'entry_signaled'
        prior = (bar.close, f) if f is not None else None
        curve.append(dict(bar=bar.ts.isoformat(), equity=equity, cash=cash, decision=decision,
                          new_entries_halted=halted))
    return dict(symbol=r.symbol, metrics=metrics(trades, curve, r.starting_cash), trades=trades, equity_curve=curve)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest='command', required=True)
    template = commands.add_parser('template', help='start an explicit worksheet from a strategy description')
    template.add_argument('description')
    build = commands.add_parser('compile')
    build.add_argument('spec', type=Path)
    test = commands.add_parser('backtest')
    test.add_argument('rules', type=Path)
    test.add_argument('ohlcv', type=Path)
    test.add_argument('--reviewed', required=True, action='store_true')
    args = cli.parse_args(argv)
    try:
        if args.command == 'template':
            # The notes are inert. No settings are inferred from free-form prose.
            print('# Strategy notes (not compiled):')
            for line in args.description.splitlines():
                print('# ' + line)
            print('# Enter every choice below. See examples/rules.txt for an example.')
            for field in fields(Rules):
                print(field.name + ' = ')
            return
        if args.command == 'compile':
            output = compiled(compile_rules(args.spec.read_text(encoding='utf-8-sig')))
        else:
            rules = read_compiled(json.loads(args.rules.read_text(encoding='utf-8-sig'), object_pairs_hook=unique))
            output = replay(rules, load_bars(args.ohlcv, rules))
        print(json.dumps(output, indent=2, allow_nan=False))
    except (OSError, ValueError, csv.Error, OverflowError) as exc:
        cli.exit(2, f'Error: {exc}\n')


if __name__ == '__main__':
    main()
