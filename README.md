# EMA Pullback Audit

## بالعربي

الفكرة من [الريل عن Vembit AI Desk](https://www.instagram.com/p/Dg4KSr9Tz7x/) هي تحويل وصف استراتيجية إلى قواعد تشغيل. في ملخص الريل ظهر مثال على EMA 9 و21 و50 مع RSI على شموع 15 دقيقة. عرض رصيد على الشاشة مش دليل على إن الاستراتيجية اشتغلت أو حققت ربح. عشان نقدر نختبرها، محتاجين قواعد دخول وخروج محددة، بيانات قابلة للمراجعة، وسجل صفقات يطابق منحنى قيمة الحساب.

المشروع مستقل وتعليمي. **محاكاة محلية فقط:** مفيش بيانات حية ولا اتصال ببورصة ولا أوامر بفلوس حقيقية. الأرقام في المثال محسوبة على بيانات اصطناعية، مش نتائج من الريل ولا دليل على ربح مستقبلي.

### من الوصف للتجربة

محتاج Python 3.10 أو أحدث، من غير مكتبات إضافية. لو بتبدأ من وصف عام، شغّل الأمر ده عشان يطلّع لك نموذج تملأ فيه الاختيارات الناقصة؛ الأداة ما بتخمنش قيم من الوصف:

```sh
python backtest.py template "EMA trend pullback with RSI" > my-rules.txt
```

المثال الجاهز `examples/rules.txt` فيه اختيارات واضحة للأصل الافتراضي، الفترة، الجلسة، المؤشرات، الفلتر، المخاطرة، الرسوم، وحد التراجع. الاختيارات دي مش من الفيديو. شغّل المثال وراجع `parameters` و`policy` في ملف JSON قبل ما تبدأ الاختبار:

```sh
python backtest.py compile examples/rules.txt > reviewed-rules.json
python backtest.py backtest reviewed-rules.json examples/synthetic.csv --reviewed > report.json
python -m unittest discover -s tests -v
```

- **الدخول:** المتوسط السريع أعلى من المتوسط الأوسط، والأوسط أعلى من البطيء. لازم الفجوة بين السريع والبطيء تعدّي الحد المحدد لتصفية السوق العرضي، وRSI يبقى داخل النطاق. الإشارة تظهر لما الإغلاق يعدّي المتوسط السريع لفوق مقارنة بالشمعة السابقة. التنفيذ على افتتاح الشمعة التالية لو متصلة ولسه في الجلسة.
- **الخروج:** وقف الخسارة والهدف بيتحسبوا من سعر الدخول. لو نفس الشمعة لمست الاتنين بعد الافتتاح، المحاكاة بتفترض الوقف الأول. لو الافتتاح عدّى أي مستوى، التنفيذ على الافتتاح. لو ترتيب المتوسطات السريع والأوسط اتقلب أو الإغلاق نزل تحت المتوسط البطيء، الخروج على الافتتاح المتاح التالي قبل فحص وقف أو هدف الشمعة دي. أي مركز لسه مفتوح في نهاية البيانات بيتقفل على آخر إغلاق.
- **المخاطرة:** حجم الصفقة هو الأقل من اللي تسمح به ميزانية المخاطرة عند الوقف، وسقف حجم الصفقة، والرصيد. الرسوم محسوبة عند الدخول والخروج. لو تراجع قيمة الحساب عند إغلاق شمعة وصل للحد، مفيش دخول جديد لباقي الاختبار، لكن قواعد الخروج بتفضل شغالة. فجوة السعر ممكن تخلي الخسارة أكبر من ميزانية المخاطرة.

`report.json` فيه سجل صفقات، منحنى قيمة الحساب عند كل إغلاق، وعدد الصفقات، نسبة الصفقات الكسبانة، متوسط المكسب والخسارة، معامل الربح، وأقصى تراجع. معامل الربح هو إجمالي أرباح الصفقات الكسبانة مقسوم على القيمة المطلقة لإجمالي خسائر الصفقات الخسرانة. النسب أو المتوسطات اللي ملهاش عينة أو مقام تظهر `null`.

## English

The [Vembit AI Desk reel](https://www.instagram.com/p/Dg4KSr9Tz7x/) inspired this project. Its summary describes 15-minute EMA 9/21/50 and RSI pullback rules. A balance displayed on a screen does not establish how the strategy traded or what it earned. A testable strategy needs explicit rules, an inspectable dataset, and a trade log that reconciles to its equity curve.

This is an independent educational project. **Local simulation only:** no live data feed, exchange connection, or real orders. The example numbers are computed on synthetic data; they are not results from the reel or evidence of profitability.

### From description to test

Use Python 3.10 or later. No extra dependencies. If you start with a vague description, generate a worksheet and fill in the missing choices. The description is kept as a note, not interpreted as executable rules:

```sh
python backtest.py template "EMA trend pullback with RSI" > my-rules.txt
```

`examples/rules.txt` contains explicit demo choices for the symbol, interval, session, indicators, filter, risk, fees, and drawdown. These are not attributed to the video. Compile the worksheet, then review `parameters` and the fixed `policy` before replaying:

```sh
python backtest.py compile examples/rules.txt > reviewed-rules.json
python backtest.py backtest reviewed-rules.json examples/synthetic.csv --reviewed > report.json
python -m unittest discover -s tests -v
```

- **Entry:** fast EMA > mid EMA > slow EMA; the fast-to-slow spread meets the sideways-market threshold; RSI is in range; and close crosses from at-or-below the fast EMA to above it. Both bars must be consecutive. The order fills at the next consecutive open if the signal close and fill are inside the same-day UTC session (start inclusive, end exclusive); otherwise it expires.
- **Exit:** the stop and target are percentages from entry. If both are touched after the open, stop wins because the OHLCV bar does not say which came first. If the open gaps through a stop or target, use the open. A close with fast EMA at or below mid EMA, or price below slow EMA, schedules an exit at the next observed open, ahead of that bar's stop/target check. An open position at the end is closed at the final close.
- **Risk:** size is the smallest amount allowed by the fee-adjusted distance to the stop, position cap, and cash. The percentage drawdown threshold permanently blocks new entries in that run once peak-to-trough drawdown measured at a bar close reaches it; exits remain active. Gaps can produce losses above the planned risk.

### Data and measurements

Provide a local CSV with `timestamp,symbol,open,high,low,close,volume`. Timestamps are bar opens, must include a timezone, and must increase without duplicates on the configured UTC grid. A missing interval cancels a pending entry. There is no simulated execution during the gap; protective exits resume at the next observed bar. Indicators use observed closes only (EMA seeded with a simple average, RSI with Wilder smoothing); no synthesized bars. Volume is validated but isn't a signal.

The trade log includes each realized net outcome after entry and exit fees. `report.json` includes count, win rate (wins divided by all closed trades, including flat trades), average win and signed average loss, profit factor (gross winning P&L divided by absolute gross losing P&L), and maximum peak-to-trough drawdown from initial equity and bar closes. Undefined metrics are `null`. The equity curve marks open positions at close before any hypothetical exit fee. The runner models one long position, fractional units, and a proportional fee, but no spread, slippage, liquidity constraints, or latency. Intrabar drawdowns cannot be recovered from the reported curve.
