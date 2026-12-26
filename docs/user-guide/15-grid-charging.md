# 15. Understanding grid charging

By default the battery may only charge from PV. Setting `allow_grid_charging: true` with a
positive `import_limit_kw` lets it buy energy from the market as well. This chapter shows
what that does, and why the resulting economics need a caveat every time you quote them.

## The three inputs

```json
"grid": {
  "export_limit_kw": 5000,
  "import_limit_kw": 5000,
  "allow_grid_charging": true,
  "import_fee_eur_per_mwh": 20
}
```

`import_fee_eur_per_mwh` is what a MWh from the grid costs on top of its market price. It is
optional, and [a section below](#what-a-fee-does) shows what it does.

Enabling the flag without import capacity is rejected as a contradiction:

```text
error: import_limit_kw must be positive when grid charging is enabled
```

The reverse — import capacity present, charging forbidden — is the correct way to describe
a site that can import but is not permitted to charge from the grid, and it is worth
knowing that this changes nothing about the schedule. Verified on the sample day: a
scenario with `import_limit_kw: 5000` and `allow_grid_charging: false` produced
byte-identical dispatch rows to one with `import_limit_kw: 0`, under a different dispatch
hash. The import limit is part of a run's identity even when it does nothing.

## The same day, both ways

The guide's sample day, with one difference: the flag. There is no fee yet.

| Figure | Grid charging **off** | Grid charging **on** |
| --- | ---: | ---: |
| Grid charge energy | 0.00 MWh | 18.99 MWh |
| Battery discharge | 8.64 MWh | 19.90 MWh |
| Export energy | 39.47 MWh | **57.50 MWh** |
| PV energy | 40.20 MWh | 40.20 MWh |
| Equivalent full cycles | 0.45 | 1.04 |
| Degradation cost | EUR 90.00 | EUR 207.29 |
| Incremental operating value | EUR 764.53 | **EUR 1,115.67** |
| NPV | EUR -3,467,411 | EUR -2,370,355 |
| IRR | -6.92% | -1.00% |
| LCOS | EUR 262.14/MWh | EUR 141.47/MWh |

Grid charging raises incremental value by 46%, more than doubles the cycle count, and cuts
LCOS by 46%. Note that **export energy exceeds PV energy** — 57.50 MWh out of a plant that
generated 40.20 MWh. The difference is bought energy resold, which is exactly what
arbitrage is, and it is the clearest signal in the summary that a run allowed imports.

## What the schedule does

| Hour | PV | Price | PV exp | PV chg | **Grid chg** | Batt exp | SOC end | Market value |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 00:00 | 0 | 45 | 0 | 0 | 0 | 5,000 | 4,791.7 | 225.000 |
| 05:00 | 0 | 30 | 0 | 0 | **3,742.9** | 0 | 8,384.8 | **-112.286** |
| 06:00 | 200 | 28 | 0 | 200 | **4,800** | 0 | 13,184.8 | **-134.400** |
| 07:00 | 800 | 30 | 0 | 800 | **4,200** | 0 | 17,984.8 | **-126.000** |
| 08:00 | 1,800 | 35 | 1,800 | 0 | 0 | 0 | 17,984.8 | 63.000 |
| 10:00 | 4,500 | 45 | 4,500 | 0 | 0 | 500 | 17,464.0 | 225.000 |
| 13:00 | 5,600 | 50 | 5,000 | 600 | 0 | 0 | 19,000.0 | 250.000 |
| 18:00 | 300 | 110 | 300 | 0 | 0 | 4,400 | 14,416.7 | 517.000 |
| 19:00 | 0 | 140 | 0 | 0 | 0 | 5,000 | 9,208.3 | 700.000 |
| 20:00 | 0 | 125 | 0 | 0 | 0 | 5,000 | 4,000.0 | 625.000 |
| 22:00 | 0 | 65 | 0 | 0 | **1,250** | 0 | 5,200.0 | **-81.250** |
| 23:00 | 0 | 50 | 0 | 0 | **5,000** | 0 | 10,000.0 | **-250.000** |

Four behaviours the PV-only schedule never shows.

**Negative market value is normal now.** The `market_value_eur` column goes negative in
every importing hour — that is the cost of energy bought, and it is correct. The interval
identity is `(pv_export + battery_export - grid_charge) x hours x price / 1000`, so an
importing hour books a cost at the same price an exporting hour books revenue. A fee does not
change this column; it has one of its own, `import_fee_eur`.

**The cheapest hours get bought.** 05:00 at EUR 30/MWh, 23:00 at EUR 50, 22:00 at EUR 65.
The battery buys into the daily troughs and sells into the 18:00–20:00 peak at EUR 110–140.

**PV goes into the battery instead of to market during import hours.** At 06:00 and 07:00
the plant produces 200 and 800 kW, and all of it charges rather than exporting — because
import and export cannot coexist at the point of connection, and those intervals are in
import mode. A real cost of the exclusivity constraint, visible in the schedule.

**The day ends by buying back to the terminal target.** 22:00 and 23:00 import 1,250 and
5,000 kW purely to restore SOC to 10,000 kWh. The battery discharged past its starting
point into the evening peak and must buy the inventory back before midnight. That
end-of-horizon repurchase is an artefact of the terminal constraint on a short horizon; on
a longer horizon it would be spread across many days instead of forced into one evening.

## What a fee does

In most markets, a MWh bought costs its price *plus* use-of-system charges, levies, taxes, and
the margin of a supplier. `import_fee_eur_per_mwh` is the sum of those, in EUR for each MWh
that the battery takes from the grid. Energy from the PV does not pay it, and neither does
an export.

The fee is part of what the optimizer weighs, so it changes the schedule and not only the
bill. The same day with grid charging on:

| Fee | Grid charge energy | Fees paid | Incremental operating value | NPV |
| ---: | ---: | ---: | ---: | ---: |
| none, or EUR 0/MWh | 18.99 MWh | EUR 0.00 | EUR 1,115.67 | EUR -2,370,355 |
| EUR 10/MWh | 11.05 MWh | EUR 110.50 | EUR 983.25 | EUR -2,784,069 |
| EUR 20/MWh | 6.25 MWh | EUR 125.00 | EUR 902.28 | EUR -3,037,052 |
| EUR 40/MWh | 5.00 MWh | EUR 200.00 | EUR 793.80 | EUR -3,375,935 |
| EUR 60/MWh | 0.00 MWh | EUR 0.00 | EUR 764.53 | EUR -3,467,411 |

**The first euros take the most trade away.** At EUR 10 the battery already buys 42% less,
because the thin spreads go first.

**From EUR 60 on, grid charging is worth nothing here.** The result is that of the same day
without it. The question to ask of a grid-charging case is therefore not only what it earns,
but how much fee it bears. `import_fee_eur_per_mwh` is a
[sensitivity parameter](21-sensitivity.md) for that reason.

**The fee is in every figure of cost.** `import_fee_eur` is a column of `dispatch.csv` and a
figure of the summary. The operating value, the NPV, and the
[LCOS](19-lcos.md) include it. The market value does not.

Without the field, a run that buys energy says so:

```text
warning: the battery takes energy from the grid at the market price alone.
import_fee_eur_per_mwh adds what else a MWh costs, such as network charges, taxes, and the
margin of a supplier; 0 says that it costs nothing else.
```

## Why these economics are still an upper bound

Two things that the model leaves out push the same direction:

1. **Charges that do not depend on the energy.** A charge for the capacity of the connection
   or for the highest import of a month is not in the model. Put it in the fixed OPEX.
2. **Market access.** No minimum bid, no gate closure, no imbalance exposure, and perfect
   foresight of every price in the horizon.

A third one can push either way: **a fee that depends on the hour.** The fee is one number for
the whole horizon, and many network tariffs are higher in the hours of the peak and lower at
night. If the battery buys in hours of one tariff period, use the fee of that period. If not,
run the lowest and the highest fee: the operating value of the real tariff lies between the two.

Add to those the fact that **grid charging often changes a project's regulatory or tax
status** — in several markets a plant that imports for storage loses a renewable
classification, an incentive, or a grid-connection category — and the figures above should be
read as a ceiling on a well-specified case, not as a forecast.

The honest way to quote one: *"With grid charging permitted, at the day-ahead price plus EUR
20 for each MWh bought, the incremental value rises from EUR 764.53 to EUR 902.28 per
modelled day."* Every clause in that sentence is load-bearing.

## When to enable it

**Enable it** when the project genuinely intends and is permitted to charge from the grid,
and you are prepared to caveat the result.

**Leave it off** when the battery is there to capture clipping and shift PV — the common
case for a co-located solar-plus-storage project — or when the regulatory position is
unresolved. Off is the default, and it is the conservative direction.

Either way, check `grid_charge_energy_mwh` and `import_fee_eur` in the summary before quoting
anything. If energy was bought and no fee was paid, the number you are about to quote depends
on an arbitrage margin that the inputs have flattered.
