# Estimation and analysis algorithms

English · [简体中文](algorithms.zh-CN.md)

Last updated: 2026-12-25, for PRD version 4. The [PRD](PRD.md) defines the requirements. This document says how things are calculated.

**[TBD]** marks places the PRD leaves open or where a change is suggested. The values given are suggestions and all count as design parameters. They are listed in the last section.

## Overview

| ID | Algorithm | Used in | Type | Milestone |
| --- | --- | --- | --- | --- |
| A1 | Which day a record belongs to | All daily statistics | Calculation | M1 |
| A2 | How much was eaten in a meal | Feeding, reports, preferences | Calculation | M1 |
| A3 | How much was eaten from a free-feeding bowl | Free-feeding bowls | Calculation | M1 |
| A4 | How much the feeder served | Automatic feeders | Fixed-value estimate | M1 |
| A5 | Daily calorie and water reference | Calculator, targets | Formula | M1 |
| A6 | Share of treats and toppers | Limit alerts | Calculation | M1 |
| A7 | Grams during a food transition | Transition plans | Calculation | M1 |
| A8 | Household water per day | Water changes | Calculation | M1 |
| A9 | Days left, when to buy, how much to buy | Stock, what to buy next | Average of actual use + automatic change detection + resampling | M1 |
| A10 | Whether a portion can be used in time | Fridge and freezer | Rule | M1 |
| A11 | Toy use and spending | Toys, monthly spending | Calculation | M1 |
| B1 | Urgent alerts | Health alerts | Rule | M2 |
| B2 | Continued decline | Health alerts | Comparison with the cat's own baseline | M2 |
| C0 | The model shared by the three questions | C1, C1a, C2 | Two-part model: untouched + censored regression (Tobit) | M3 |
| C1 | Which cans the cat likes | Preferences, reports, suggestions | The can effects in the model | M3 |
| C1a | Which ingredients the cat likes | Preferences, reports | The ingredient effects in the model (multiple membership) | M3 |
| C2 | Whether this meal went well | After pickup, Today page, reports | Comparison with the usual meal in the same slot | Simple version in M1, model in M3 |
| C3 | Combinations and boredom | Preference conclusions | Interaction term, before and after comparison | M3 |
| C4 | Extra meals | Feeding | Rule | M1 |
| C5 | Toy preferences | What the cat likes to play with | Same as C1 | M3 |
| C6 | Which meal of the day goes best | Cat page, reports | Descriptive statistics + food effect removed | M3 |
| D1 | What to serve and play with | Feeding reminder, play | Filter, sort, Thompson sampling | M3 |
| D2 | Retrying disliked items | Suggestions | Rule | M3 |
| E1 | Comparison with the previous period | Weekly and monthly reports | Descriptive statistics | M4 |
| E2 | What changed in a report | Weekly and monthly reports | Before and after comparison | M4 |
| F1 | Whether there is enough data, and how much longer | All predictions and analyses | Counting and estimation | M1 |

Only A9, part C and D1 use statistical methods. The rest are formulas or rules that can be checked by hand. No machine learning platform or AI service is needed. For why these methods were chosen, see "Survey of existing solutions". For the thresholds, see "Simulation checks".

## Common rules

1. **Not fed, unknown and not eaten are three different things.** A meal marked "not fed" never enters an average of how much was eaten, and does not count as a refusal.
2. **Unknown is not 0.** Meals with no leftover amount, a shared bowl or "fed as planned" do not enter any average. They only count towards "N meals unknown".
3. **If there is not enough data, say so.** Every result carries its number of valid records. Below the minimum, it shows "Not enough records" and no number.
4. **Estimates keep their label.** Results that use a feeder's fixed grams or a proportional split are still labelled "estimate" after aggregation.
5. **Do not guess causes.** Adjusted results are given only when the data can separate the effects. When it cannot, state the fact that prevents it.
6. **Assisted water and food never enter** the eaten share, preferences, which meal goes best, or water intake.

## A. Basic calculations

### A1 Which day a record belongs to

```text
day = date(household local time − day boundary hours)
```

Convert UTC to the household's clock time first, then subtract. Clock time is also used across daylight saving changes. The day is calculated and stored on save, so changing the boundary later does not affect old records.

### A2 How much was eaten in a meal

```text
leftover = total weight with bowl − empty bowl weight   (when "Weigh with the bowl" is on; otherwise leftover is entered directly)
eaten = total served − leftover
eaten share y = eaten ÷ total served
kcal eaten = Σ grams eaten of each component × kcal per 100 g ÷ 100
```

- When only the leftover of the whole meal is known, it is split across components in proportion to the weight served, and labelled "split estimate".
- When the leftover is larger than the amount served (usually added water or a weighing mistake), ask the user to check. Do not change it to 0.
- If a component has no calorie value, the meal shows grams only, not kcal.

### A3 How much was eaten from a free-feeding bowl

```text
eaten in the period = leftover at last weighing + food added since − leftover at this weighing
per day = eaten in the period ÷ hours between weighings × 24
```

If a day's weighing is missed, the two days are combined into a daily average. No per-day figures are made up. With several cats, only the household total is calculated.

### A4 How much the feeder served

```text
amount served = portions × grams per portion
grams per portion = the value the user entered, or the total of n portions in a row ÷ n (optional calibration)
```

The error of a single serving cannot be known without hardware, so it is only labelled "estimate".

### A5 Daily calorie and water reference

```text
RER = 70 × weight_kg^0.75
daily calories = RER × factor (calculated once for the lower and once for the upper limit)
main food grams = daily calories ÷ kcal per 100 g × 100
total water per day = between 50 × weight_kg and 80 × weight_kg^0.75
water still to drink = total water per day − water in the day's food
```

Factors and sources are in "Standards and sources" in the PRD. Example: a 4 kg neutered adult cat has an RER of about 198 kcal, 238–277 kcal a day and 200–226 mL of total water. Nothing is calculated for kittens, pregnant or nursing cats, or cats with a chronic illness.

### A6 Share of treats and toppers

```text
share = kcal of "other" foods that day ÷ target kcal that day
```

Notice at 8%, warning at 10%. If some treats have no calorie value, write "at least X%".

### A7 Grams during a food transition

With target calories K for the day, new food weight share r (25% / 50% / 75% / 100%), and kcal per 100 g of the new and old food kn and ko:

```text
total grams G = 100 × K ÷ (r × kn + (1 − r) × ko)
new food = r × G, old food = (1 − r) × G
```

The ratio is set by weight, and the total grams keep the calories unchanged. If either food has no calorie value, keep the original total and only apply the ratio, and explain that calories may change.

### A8 Household water per day

```text
evaporation = control bowl poured − control bowl left          (scaled to the same duration, when there is a control bowl)
per day = (poured − left − evaporation) ÷ days between changes
```

Only the household trend is shown. A change where water was spilled or topped up can be marked as not counted.

### A9 Days left (stock forecast)

**Step 1: use per day.** Only actual records are used. The user is not asked how much they normally serve:

```text
use per day r = actual use in the last 28 days ÷ valid days in that period
```

- With fewer than 28 days, use the days available. A day with a "not recorded yet" meal is not a valid day.
- **Detecting a change in use** (dry food and total cans only, checked daily): compare the average of the last 7 days with up to 21 days before that. If the difference is over 15% and over 3 standard errors, restart from the first of those 7 days and stop using anything older. The app shows "Being used faster than before". A single can product and treats naturally vary a lot, and detection makes them worse, so it is not used there.
- Medicine: subtract dose by dose along the health plan until there is not enough for one dose. Litter: stock ÷ (amount per full change ÷ days between changes), summed over litter boxes.

**When forecasts start** **[TBD]**

| Item | "About" | "Earliest / latest" |
| --- | --- | --- |
| Dry food, total cans | 7 valid days | 21 valid days |
| A single can product, treats, toppers | 28 valid days, used on at least 4 of them | Same |
| Medicine, litter | As soon as the plan or interval is set | No range |

Before that, show "No forecast yet. 3 of 7 days recorded, about 4 more days at the current pace", calculated as in F1. For a single can product that is not ready, write "See total cans first".

**Step 2: give a range, not one number.** Draw at random from the daily use of the last 28 days (or since the change, if use has changed), subtract day by day until the stock runs out, and repeat 300 times. The middle result is "about N days left", and the 10th and 90th percentiles are "earliest" and "latest". Until there is a range, purchase reminders use "about" minus a quarter in place of "earliest".

Example (illustrative): "Chicken cans: about 18 days, earliest 13, latest 24".

**Step 3: when to buy and how much.**

```text
remind when: earliest run-out days ≤ delivery days (default 5, adjustable per product)                [TBD]
amount to buy = (delivery days + days to keep in stock) × r − current stock, rounded up to whole packs
```

If it cannot be used before it expires, reduce the amount to what can be used, and explain.

**Rules**

- **Look at total cans first.** Which day a single product comes up is not fixed, so the total is much more stable. The stock page starts with "Cans in total will last X days", then lists the range for each product. When one product runs out the others are used faster, and the total is not affected.
- Batches of the same product are combined, and the earliest to expire is used first. The part that will not be used before expiry shows "may not be finished in time".
- **Missing records make stock look too high.** When there are meals "not recorded yet", write "4 meals not recorded, there may be about 160 g less". Nothing is deducted automatically. Those days are not valid days.
- When a stock count changes the quantity, the difference counts as use since the last count. "Thrown away" and "given away" do not count as use.

Why it changed: the original "average of the last 7 days" depended on luck for rotated cans and treats, because they may or may not be used in a given week. See "Simulation checks".

### A10 Whether a portion can be used in time

Find the next meal that can use this can: the tags allow it, and the previous meal is not the same product.

```text
time of the next possible meal > expiry time  →  ask at feeding time "Use it this meal or throw it away?"
```

Times follow the feeding plan. Meals fed at intervals use the actual time of the previous meal plus the interval.

### A11 Toy use and spending

```text
time in use = retirement date (today if not retired) − date of first play
cost per play = price ÷ number of plays
monthly spending = purchases that month + vet costs + care costs not linked to a vet visit
```

When comparing brands, a brand needs at least 2 toys before a conclusion is written **[TBD]**. Otherwise only the data is listed. Toys still in use have not reached the end of their life, so "average time in use" only counts retired toys, and says how many are still in use.

## B. Health alerts

### B1 Urgent alerts

These are all fixed rules with no statistical model. Standards and sources are in the PRD.

| Alert | Algorithm |
| --- | --- |
| Not eating at all | Every known meal within 24 hours has y ≤ 5% **[TBD]** (the PRD only says "close to 0"), no treats, and no unknown meals |
| No poop | Now − last poop > 48 hours, a poop was recorded on each of the last 7 days, and the cat has its own litter records |
| Difficulty urinating, blood in vomit | Triggered as soon as it is ticked |
| Frequent vomiting | Vomiting other than hairballs: ≥ 2 times in 7 days, or ≥ 3 times in 24 hours |

The first two depend on time passing: every new eating or poop record moves the notification to "last time + 24 / 48 hours". Unknown meals also push back "not eating at all", so a cat that always eats from a shared bowl never gets this alert. This is a known limitation.

### B2 Continued decline

Each cat is compared with itself. The baseline is the average of valid days in the N days before the days being judged. The days being judged are excluded, or the decline would lower its own baseline.

| Item | Baseline | Trigger |
| --- | --- | --- |
| Any memo item | None | "Poor" 2 days in a row |
| Eating, kcal | 14 days | Below 70% of baseline 2 days in a row. A day with more than half its meals unknown is not judged |
| Fecal score | None | ≥ 5 twice in a row, or 1 twice in a row |
| Number of urine clumps | 7 days | Differs by > 50% 2 days in a row, **[TBD]** and by at least 2 clumps |
| Water | 14 days | Differs by > 50% (only when amounts are entered) |
| Play engagement | Previous 28 days **[TBD]** | Average of the last 7 days < 70% of baseline and outside normal variation, see below **[TBD]** |
| Hairballs | None | ≥ 3 in 7 days |

Three additions:

- **Minimum baseline days [TBD]**: a 14-day baseline needs at least 7 valid days, a 7-day baseline at least 4, and the 28-day play baseline at least 21. With fewer, nothing is judged, and the app shows how many are missing (see F1). Otherwise the first days of use would produce false alerts.
- **How a decline in play is calculated**: engagement has only four levels and there are only one or two plays a day, so single days jump around. In simulation, "below 70% of usual 3 days in a row" gave at least one false alert within 55 days for 48% of cats with no change. So the 7-day average is used and compared with the cat's own variation:

```text
daily engagement = average engagement of that day's plays (0–100); days without play do not count
baseline b, variation s = mean and standard deviation of the 28 days before the last 7
m = average of the last 7 days
trigger: m < 0.7 × b  and  (b − m) ÷ (s × √(1/7 + 1/28)) > 3
```

  Example: usual level 60, variation 15, last 7 days 38. 38 < 42, and 22 ÷ (15 × 0.423) = 3.5 > 3, so it triggers. An average of 45 would not. In simulation false alerts fell to 10%, and a clear decline was found within 14 days in 77% of cases, usually in about 6 days. The number of days under the square root is the actual number of valid days. This is not an urgent alert, so a few days' delay is acceptable. Sudden low energy is covered by the memo and eating alerts.
- **The 70% eating threshold also needs checking against real data**: with 10% day-to-day variation there are almost no false alerts, and with 20% about 34% of cats get one within 75 days. Missing a cat that has stopped eating costs more, so it stays for now and will be adjusted after the M2 trial.
- **Minimum difference in urine clumps**: with 2 a day normally, it takes 4 to be "2 more". With percentages alone, going from 1 to 2 would trigger.

No poop or urine record may just mean it was not recorded. It is not treated as 0.

## C. Preference analysis

It answers three questions:

1. **C1: which cans the cat likes and dislikes.**
2. **C1a: which ingredients in the cans it likes and dislikes.**
3. **C2: whether this meal went well.**

Conditions: a meal may contain several foods, portion sizes differ, and appetite differs between breakfast and dinner. Only what the app already records is used: how much of each food was served, how much was left, which meal, when, which toppers, and the main ingredients of the can. There is no change to feeding, no testing and no questions to answer.

### C0 The model shared by the three questions

**Unit**: a usual meal = 100.

```text
usual meal U = average kcal eaten per meal in the last 28 days (without extra meals)
eaten this meal = kcal eaten ÷ U × 100
```

With fewer than 7 valid meals, U is "target calories ÷ meals per day". Foods without a calorie value are only compared by grams with foods of the same kind.

**Splitting a meal**

```text
how much it wants this meal = usual
             + main food effect (several main foods are weighted by their share)
             + topper effect
             + meal slot effect (appetite differs between breakfast and dinner)
             + time since the last meal, whether thawed
             + appetite that day (the part nothing else explains)

effect of a can = ingredient effects × share + texture effect + the can's own deviation
```

Each question uses one part: C1 takes the effect of the can, C1a takes the effect of the ingredients, and C2 looks at whether this meal was above or below the usual meal.

**How leftovers are used**

| This meal | What it tells us |
| --- | --- |
| Some left | That is how much it wanted |
| Finished (≥ 95%) | It wanted **at least** this much, not exactly this much |
| Untouched (≤ 5%) | Recorded separately as "untouched" and counted in the refusal rate. It does not lower the score: the cat may have been unwell or frightened, or the food may have been out too long |

So 60 g served with 20 g left and 40 g finished are the same amount eaten, but the second is at least as good as the first. Leaving food because a lot was served is not taken as dislike.

**Why the effects can be separated**: the same can appears in different meals, with different foods and in different amounts. Estimating everything together keeps "breakfast is always bigger" or "goat milk was added" from being credited to the can. Things that always appear together cannot be separated, and the app says so: "This can and goat milk are always served together, so they cannot be told apart". When leftovers can be weighed separately, those numbers are used directly.

**How it is solved**

```text
some left:  normal density((eaten − expected) ÷ σ) ÷ σ
finished:   1 − normal cumulative((served − expected) ÷ σ)
objective:  Σ weight × log(probability) − ½ × Σ λ_g × β_g²
weight = 0.5 ^ (days ago ÷ 90)
```

- This is a censored regression (Tobit, Tobin 1958), with untouched meals handled separately (two-part model, Cragg 1971). It is solved with EM, and NumPy and SciPy are enough.
- The half-life is 90 days (decided 2026-12-25). The original 21 days forgets too fast: in simulation, conclusions stopped increasing after about 2 months. With 90 days, clear conclusions were still right 94%–96% of the time for cats whose tastes slowly change. Short-term changes are handled by "boredom" (C3).
- The ridge penalty first pulls a can with little data towards the average of cans with the same ingredients and texture. λ is fixed: one cat has too little data to choose it reliably.
- Refusal rate = (untouched meals + 4 × this cat's average refusal rate) ÷ (total meals + 4). It is not shown with fewer than 3 untouched meals, and counts as 0 in suggestions.
- Meals that do not enter C1 or C1a: not fed, amount unknown, extra meals, days with a health alert or "poor" energy, meals followed by vomiting, and meals during a food transition.
- It is recalculated on the server as soon as a pickup is saved. See "How the backend runs it".

**Meals where something was added to coax the cat**

Coaxing only happens when the cat does not want to eat, so it cannot enter the model as an ordinary topper. In simulation, freeze-dried food that really made the cat eat 25 more came out as −19 when treated as an ordinary topper, which is the wrong direction. Instead:

```text
main food observation = what it ate by itself before anything was added, treated as "some left"
coaxing effect        = amount eaten after coaxing − amount eaten before
times it worked       = meals where it ate 20% or more extra after coaxing ÷ coaxed meals            [TBD]
```

- If only a rough amount before coaxing was chosen, it is treated as an interval: nothing 0–5%, a little 5–25%, about half 25–75%, most 75–95%. In simulation a rough choice was as accurate as weighing (0.89), so no weighing is needed.
- Nothing eaten before coaxing counts once as "would not eat by itself" in the refusal rate. Health alerts still look at whether it ate in the end.
- If the amount before coaxing was not entered, the meal does not enter the main food estimate.
- The coaxing effect is shown after at least 3 times. The cat might have eaten anyway after a while, so the app writes "ate 25 more on average after freeze-dried food was added", not "freeze-dried food made it eat more".
- If several things were added one after another, they are only separated when the amount before each one is known. Otherwise they are reported together.
- More meals needing coaxing may be an early sign of falling appetite. No two authoritative sources giving a threshold were found, so it is only listed in the weekly report and the vet PDF, compared with the previous period, with no alert.

### C1 Which cans the cat likes and dislikes

**Wanted amount**: for the same usual meal, served alone with no topper, how much of this can the cat is expected to want. 100 = a usual meal. Each can is compared with the average of all cans this cat has eaten:

| Shown | Condition |
| --- | --- |
| Likes / dislikes | At least 3 meals, and the difference from average is > 1.4 standard errors |
| Probably likes / probably dislikes | At least 3 meals, and the difference is 0.85–1.4 standard errors |
| Neutral | About average, with a small error |
| Can't tell yet | Everything else |

The multipliers are design parameters **[TBD]**: 1.4 matches a relaxed 80% interval, and 0.85 means being about 80% sure of the direction.

- Examples: "Fish can 118, likes it (9 meals)", "Beef can 82, dislikes it (7 meals, 2 untouched)".
- Opening an item shows which meals, how much was served and eaten, and what else was served.
- The comparison is with the cat's own average, so a cat that likes everything does not get "likes" on every can.
- A can that is almost always finished follows the same rule. If others are often left and this one never is, that is evidence in itself.
- Dry food and other main foods use the same algorithm and are listed separately.
- The number of valid meals is adjusted by weight: `(Σw)² ÷ Σw²`, so very old records do not make it look like there is plenty of data.
- "Top 3 favourites" in reports are taken from "likes" and "probably likes", sorted by wanted amount. If there are fewer, fewer are listed.

### C1a Which ingredients the cat likes and dislikes

**Principle**: an ingredient's own effect can only be worked out when it appears in different cans. Example (illustrative):

| Can | Ingredients | Wanted amount |
| --- | --- | --- |
| A | Rabbit | 112 |
| B | Rabbit, chicken | 106 |
| C | Chicken | 92 |
| D | Beef | 85 |

B lies between A and C, which supports "it likes rabbit, not chicken". If only B had been served, there would be no way to know which one matters.

```text
ingredient effect in a can = Σ share × effect of that ingredient
share = 1 ÷ number of ingredients          e.g. rabbit and chicken count 0.5 each
effect of an ingredient = category effect (poultry / red meat / fish / other seafood / egg / rabbit and other meat) + its own deviation
```

The user is not asked for percentages or order, and ingredients are weighted equally (decided 2026-12-25). In simulations where the true shares are not equal, compared with shares based on order, the proportion of correct conclusions stayed about the same, and the share of cats with a clear ingredient conclusion was usually 5–10 points lower, meaning results come slightly later. This structure is called a multiple membership model (Browne et al. 2001), and follows the same idea as conjoint analysis in market research (Green & Srinivasan 1978).

**What gets the credit first**: if the cat likes several cans with rabbit, the credit goes to rabbit. If it likes only one of them, the credit goes to that can, perhaps for its process, smell or brand. The ridge penalty (Hoerl & Kennard 1970) does this automatically.

**What is shown**: the same levels as C1, with these extra conditions:

1. The ingredient appears in at least 2 cans and 6 meals in total, and cans without it have been served too.
2. It does not always appear together with another ingredient. If it does, write "Chicken and bonito always appear together, so they cannot be told apart".
3. If the ingredient is uncertain but its category is clear, name the category: "Likes fish, can't tell which kind yet".

**Limits**: this estimates how the ingredients on the label relate to how much is eaten. Flavourings, fat and process are not on the label and cannot be separated. Ingredients in toppers are not included for now. Vague labels such as "fish and meat" go to "other" and get no conclusion.

### C2 Whether this meal went well

Appetite differs between breakfast and dinner, so a meal is compared with **the usual meal in the same slot**, not with the average of the whole day:

```text
score of this meal = eaten this meal ÷ how much it would usually want at this meal × 100
usual for this meal = the C0 model's prediction: same slot, same time since the last meal, averaged over what it usually eats
```

| Shown | Condition [TBD] |
| --- | --- |
| Ate well | Score ≥ 120, or finished with a score ≥ 100 |
| Normal | Some left, score 80–120 |
| Finished, normal | Finished, but less than usual was served (score < 100). It might have eaten more, so this is neither bad nor good |
| Ate poorly | Some left, score < 80 |
| Untouched | Ate ≤ 5% |

Example (illustrative): it usually eats 45 g at breakfast and 35 g at dinner.

| This meal | Score | Shown |
| --- | --- | --- |
| Breakfast, 50 g served, 30 g eaten | 67 | Ate poorly |
| Dinner, 50 g served, 30 g eaten | 86 | Normal |
| Dinner, 45 g served, finished | 129 | Ate well |
| Breakfast, 40 g served, finished | 89 | Finished, normal |

The same 30 g is poor at breakfast and normal at dinner.

- **One more sentence states a fact about the food**, using the C1 conclusion and without guessing the cause: "Ate poorly. It usually dislikes this one", or "Ate poorly, but it usually likes this one, so this is unusual".
- It is shown right after pickup. The usual meal is calculated from a model that excludes this meal, or the meal would be compared with itself.
- Before the model starts (fewer than 40 meals), the usual meal is the average eaten in the same slot over the last 28 days, with at least 5 valid records in that slot **[TBD]**, labelled "preliminary".
- Extra meals have no usual meal in the same slot and are not rated. Meals during illness or a food transition are rated, but do not enter C1 or C1a.
- Coaxed meals are rated on what the cat ate by itself before coaxing, with a separate note on how much it ate after.
- This is not a health alert. Continued decline is still covered by B1 and B2.

### How the backend runs it

All three analyses run automatically in the FastAPI backend, with no R, machine learning platform, AI service or manual step. The iPhone only shows results.

**When it runs**

1. When a leftover is entered or a record is changed or deleted: save the record, then recalculate this cat at once and return the result with the same request.
2. On the first read of the day, if the last result is not from today, recalculate first, because the weight of old records falls every day.
3. No scheduled job is needed. If the calculation fails, the record is still saved, and the previous result is returned with its time.

**Steps of one recalculation**

```text
1. Load all usable meals of this cat: amount of each food, leftover, slot, time, toppers, ingredients
2. For a newly picked up bowl: work out the usual meal from the previous model, rate this meal and store the rating
3. Fewer than 40 meals: stop here and return "collecting data" with the progress
4. Solve the C0 model with all usable meals
5. Store the estimate, error and conclusion for every can and ingredient
```

- A meal's rating is fixed and stored at pickup and does not change with the model later. It is only recalculated when that meal's record is changed.
- Every result carries an algorithm version, so results from older versions can be told apart after a change.

**Time**: solving only, on one core of the development Mac (without database access; a server may be somewhat slower):

| Records | Roughly (3 meals a day) | Solving |
| --- | --- | --- |
| 90 meals, 10 cans | 1 month | 5 ms |
| 1100 meals, 40 cans | 1 year | 10 ms |
| 3300 meals, 80 cans | 3 years | 26 ms |

Peak memory of the whole Python process is about 100 MB.

**Code structure**: the algorithm lives in its own module that takes arrays and returns results without touching the database, so it is easy to test. Required tests:

- With fixed simulated cats, the direction for cans and ingredients must be right, and the meal ratings must match the examples in C2.
- The solution matches SciPy's general optimizer.
- When everything is finished, everything is untouched, there is only one can, or two ingredients always appear together, it must not fail or draw unfounded conclusions.

### C3 Combinations and boredom

- **Only eats it with a topper**: the wanted amount is low without a topper and high with a particular one.
- **Do not go well together**: when they appear together in at least 3 meals and separately in at least 3 meals each, add a "main food × topper" term. A conclusion is drawn only when the whole interval is negative.

**Boredom** is checked once a week, for each food:

1. Split the meals of this food into the last 14 days and earlier, with at least 3 meals in each. Otherwise it is not judged.
2. Use the C1 model to estimate the wanted amount for both periods together, still removing the other effects (slot, topper, hunger). Time weights are not used here, or the earlier data would be suppressed.
3. Calculate the gap and its error:

```text
z = (recent − earlier) ÷ standard error of the difference
```

4. Notify only when all three hold **[TBD]**: z ≤ −2.5, recent is at least 20% below earlier, and the check holds two weeks in a row.

Example: earlier 105, recent 78, standard error of the difference 9. z = −3.0, down 26%. If it still holds next week, show "It has wanted about a quarter less of the chicken can recently. Try something else first and come back to it in a few days".

**Why not the more common 2 standard errors**: a single check has about 5% false alerts, but with 8 foods checked every week they add up. Simulation (8 foods, no change at all, 8 weeks of checks):

| Rule | At least one false alert | Found within 30 days after a real 35% drop |
| --- | --- | --- |
| 1 standard error | 100% | 98% |
| 2 standard errors | 71% | 78% |
| 2 standard errors + 15% drop + two weeks in a row | 22% | 54% |
| **2.5 standard errors + 20% drop + two weeks in a row** | **8%** | **38%** |

The cost is slower detection. Boredom is not urgent, and the wanted-amount curve is always visible on the cat page, so fewer alerts are better. "Likes it more recently" uses the same thresholds in the other direction.

### C4 Extra meals

A feeding outside the plan. It is a separate record and does not count as breakfast, lunch or dinner.

- It is deducted from stock and counts towards the day's calories, eating alerts and the stock forecast.
- It does not enter preferences (C1) or which meal goes best (C6): the amount and time of extra meals are not regular, and preferences only look at usual meals.
- It affects how hungry the cat is at the next meal, so "time since the last meal" is counted from the extra meal.

### C5 Toy preferences

This uses the same code as C1. The four engagement levels become 0, 33, 67 and 100, and the lowest and highest are treated as "at most" and "at least". The factors are: the toy, how many toys were used in the same play, time since the last play with this toy, which play of the day it is, and time since the last meal. Toy effect = type effect + motion effect + its own deviation.

The distances between the four levels may not be equal, so this is a simplification. Several toys in one play affect each other and would make the error look too small, so the observations of one play share the weight equally and add up to 1 **[TBD]**.

### C6 Which meal of the day goes best

This differs from C2. C2 rates one meal on one day. This compares breakfast, lunch and dinner over the long term. Two numbers are given. For coaxed meals both use the amount eaten before coaxing, with a note "X of these needed coaxing".

**First: how much was actually eaten.** Plain averages, no model:

```text
average grams, kcal and amount served      plain average over meals
average eaten share                        plain average of each meal's share
finish rate                                meals with y ≥ 95% ÷ valid meals
recent change                              average of the last 14 days − average before that (at least 3 meals each)
```

With fewer than 3 valid meals, write "Not enough records".

**Second: how the meal itself does once the food effect is removed.** The question is "if every meal had the same food, which one would be eaten more":

1. The C0 model already contains food, topper and slot effects together.
2. Take everything this cat ate in the last 28 days, foods and toppers, as one "standard menu".
3. Use the model to predict how much it would want if that menu were served at breakfast, lunch and dinner.
4. The differences between the three numbers belong to the meal itself. This is called standardization (g-computation, Robins 1986).

Example (illustrative):

| | Breakfast | Lunch | Dinner |
| --- | --- | --- | --- |
| Actually eaten (usual meal = 100) | 92 | 115 | 95 |
| Food effect removed | 101 | 103 | 97 |

"Lunch is eaten most, mainly because it likes what is served at lunch. With the same food, the three meals are about equal."

**Hunger**: breakfast usually follows the longest gap, and being hungry is part of why breakfast goes well, so the second number does not remove it. The details can also show the result with the time gap removed. If the gaps are the same every day this cannot be separated, and it is not shown.

**Can it be separated**: only if the same kind of food has been served at different meals. If cans are only served at lunch, no algorithm can tell whether lunch or the cans are the reason. The test:

```text
remaining uncertainty = error of the difference between two meals ÷ error with no data at all
> 60%  →  cannot be separated, state the fact only: "Cans have only been served at lunch, so we can't tell whether it is lunch or the cans"   [TBD]
≤ 60%  →  show the adjusted number; say "different" only when two meals differ by more than 2 standard errors, otherwise "about the same"
```

## D. Suggestions

### D1 What to serve and what to play with

**Step 1: filter.** Remove items that are out of stock, not allowed at this meal or past their fridge limit, the same can as the previous meal, and toys that are put away or retired. When a vet has restricted the food, keep prescription food only.

**Step 2: tiers.** About to expire in the fridge → frozen (oldest first) → others. An earlier tier always comes before a later one, whatever the cat likes. Items manually tagged "dislikes" do not enter the first two tiers. Instead the user is asked to deal with the portion.

**Step 3: score within a tier.**

```text
score = sampled wanted amount − cooldown

sampled wanted amount = one random draw from the normal distribution "expected wanted amount ± error", × (1 − refusal rate)   [TBD]
cooldown (food) = 30 × 0.05 ^ (meals in between ÷ 2)       just eaten −30, 1 meal between −6.7, 2 meals −1.5
cooldown (toys) = 30 × 0.05 ^ (hours since ÷ 24)           just played −30, after 12 hours −6.7, after 1 day −1.5
```

One random draw is Thompson sampling (Russo et al. 2018). Foods with plenty of data draw about the same number each time. Foods with little data, or not eaten for a long time, have a larger error and sometimes draw a high score, so they get a chance naturally. No separate rule such as "10% random suggestions" is needed.

**Step 4: take the first 3.** When the D2 conditions are met, the third place can be given to a retried food, and this is stated.

**Step 5: write the reason.** Use whatever actually decided it: tier, cooldown, wanted amount or retry. Nothing is made up.

Example (invented numbers, for illustration): lunch, and the previous meal was dry food A.

| Food (refusal rate taken as 0 for simplicity) | Tier | Expected wanted amount | Drawn | Cooldown | Score | Rank and reason |
| --- | --- | --- | --- | --- | --- | --- |
| Chicken can (frozen 2 days) | Frozen | 95 ± 6 | 93 | −1.5 | 91.5 | 1 "Frozen for 2 days, use it first" |
| Fish can | Other | 98 ± 12 | 104 | −1.5 | 102.5 | 2 "Likes it, not eaten for 2 meals" |
| Beef can | Other | 85 ± 6 | 83 | 0 | 83 | 3 "Not eaten for 5 meals" |
| Dry food A | Other | 105 ± 4 | 107 | −30 | 77 | Not listed, "Eaten at the previous meal" |

**Details**

- The same cat, meal and day use a fixed random seed, so refreshing does not change the suggestions.
- Manual tags come first: with "likes", the sampled amount is at least 100. With "dislikes", only D2 applies.
- With too little data (see F1) nothing is sampled. Items are sorted by tier, then by longest time since eaten, with the note "Still learning its tastes, suggesting by rotation for now".
- When several cats eat together, each cat gets a score and the lowest one is used for sorting, so that no cat goes without eating.
- Toys follow the same steps without step 2. Retries go in the first play of the day.
- Each time, the candidates, scores, reasons and the final choice are stored in `recommendation_log`. After the trial, the wanted amount for "took the suggestion" and "chose something else" will be compared. Foods and timing differ between the two, so this is for reference only.

### D2 Retrying disliked items

A retry is suggested only when all of these hold: the last 2 meals both have y ≥ 80%, there is no health alert that day, the previous meal was not refused, and nothing was retried in the last 5 meals. After 3 rejections in a row it is not suggested for 30 days. "Rejected" means y < 20% **[TBD]**. When served together with something it likes, this is only judged if the leftovers were weighed separately.

## E. Reports

### E1 Comparison with the previous period

- Daily calories only use valid days, meaning more than half of that day's meals are known. "6% more than last week" is written only if both periods have at least 4 valid days **[TBD]**. Otherwise write "Not enough records this period".
- A change under 5% **[TBD]** is written as "about the same as last week".
- Months have different lengths, so daily averages are always compared, never totals.
- The top 3 favourites come from "likes" and "probably likes", and the bottom 3 from "dislikes" and "probably dislikes". If there are fewer, fewer are listed.

### E2 What changed in a report

1. Store every number and conclusion shown when the report is made.
2. When a record in that period is added, changed or deleted, mark the report as needing an update.
3. On opening, recalculate using only records from before the end of the period, and compare each item with the previous version.
4. It counts as a new version only if something shown has changed. Record the time, who changed which records, and the old and new value of each item.

For the rules and screens, see "Weekly, monthly and vet reports" in the PRD.

## F. Collecting data

### F1 Whether there is enough data, and how much longer

Each feature has its own start condition and starts automatically when it is met.

| Feature | Start condition | Roughly, with regular records |
| --- | --- | --- |
| Urgent alerts with fixed rules (difficulty urinating, blood in vomit, 24 hours without eating and so on) | None | Available at once |
| No-poop alert | Poop recorded 7 days in a row | 1 week |
| Days left: dry food, total cans | 7 days of records | 1 week |
| Days left: a single can product, treats, toppers | 28 days of records, used on at least 4 of them | 4 weeks |
| Days left: medicine, litter | Health plan or change interval set | Available at once |
| Earliest and latest for dry food and total cans | 21 days of records | 3 weeks |
| Which meal goes best: actual | 3 valid records per slot | 3–4 days |
| Change in urine clumps | 4 valid days plus the 2 days being judged | 1 week |
| Eating less | 7 valid days plus the 2 days being judged | 9–10 days |
| Food preferences and personal suggestions | 40 valid meals, at least 3 foods; each food also needs 3 meals | About 2 weeks at 3 meals a day |
| Which ingredients it likes | 100 valid meals, at least 6 main foods, and the C1a conditions **[TBD]** | About 5 weeks at 3 meals a day |
| Whether this meal went well | 5 valid records in the same slot (preliminary); the model after 40 valid meals | 5–6 days |
| Which meal goes best: food effect removed | 90 valid meals, and separable **[TBD]** | About 1 month at 3 meals a day |
| Toy preferences | 20 toy records, at least 3 toys **[TBD]** | About 2–3 weeks at 1–2 toys a day |
| Comparison with the previous period | 4 valid days in both periods | From the 2nd weekly report |
| Less play | 21 valid days in the previous 28, plus the last 7 days | 4–5 weeks |
| Boredom | 5 weeks in total; 3 meals of a food in both the last 14 days and earlier; holds two weeks in a row | About 6 weeks |

```text
days to go = (records needed − records so far) ÷ average new valid records per day in the last 7 days, rounded up
```

- On first use, the last onboarding page lists what is available at once and what needs time.

**How long results usually take**

Meeting the start condition only means results begin to appear, not that everything has an answer. The figures below are simulated with 3 meals a day, a 90-day half-life and slowly changing tastes, 80 cats per setting. The ranges run from "about 40% of meals finished" to "about 70% finished" (10 cans):

| Recorded for | Cats with a clear conclusion on at least 1 can | Cans that can be told apart (clear + probable) | Cats with a clear conclusion on at least 1 ingredient |
| --- | --- | --- | --- |
| About 2 weeks (40 meals) | 66%–71% | 28%–30% | Not started |
| About 1 month (90 meals) | 89%–92% | 44%–53% | Not started (about 40% when it starts at 100 meals) |
| About 2 months (180 meals) | 96%–99% | 54%–62% | 45%–56% |
| About 4 months (360 meals) | 100% | 66%–74% | 52%–64% |

- With few cans, single cans get results sooner and ingredients later. With many cans it is the other way round. With only 5 cans, just 24%–42% of cats have a clear ingredient conclusion even after 4 months.
- Some can never be told apart, because the cat likes them about equally. So the wording says "usually" and never promises a date.

**Wording for users**

| State | Text |
| --- | --- |
| Just started | "No results yet. 12 of 40 valid meals so far, about 10 more days at the current pace" |
| Started | "3 of 10 cans can be told apart. Usually about half after 1 month of records, and about 60% after 2 months" |
| A can with fewer than 3 meals | "Needs 2 more meals" |
| A can with many meals that still cannot be told apart | "15 meals so far, about the same as the others", with no waiting time |
| Ingredients not started | "No results yet. About 3 more weeks, and at least 6 cans tried (4 so far)" |
| No recent valid records | "Analysis starts when you keep recording", with no number of days |

The numbers after "usually" follow the table above, converted to this user's own pace: work out the days left to 90 and 180 meals, then write them as weeks or months.

- Progress is shown where the feature will appear: "Learning Mikan's tastes: 26 of 40 meals, about 5 more days at the current pace". With no valid record in the last 7 days no estimate is given, only "Starts when you keep recording".
- Only valid records count. Meals without a leftover amount do not, and the app says "6 meals have no leftover amount. Filling them in makes this faster".
- When it starts, the Today page says once "Taste analysis has started". There is no separate notification.
- After a long break, if valid data falls below the condition, it goes back to "collecting data" with the reason. It does not disappear silently.

Why 40 meals: under ideal conditions the correlation between the estimated and true ranking is about 0.7 at 40 meals and 0.85 at 100. Under poor conditions, with 70% of meals finished, it is only about 0.44 at 40, 0.65 at 100 and 0.73 at 200. So results are labelled "preliminary" from 40 meals until 100, and C1 still decides whether each food gets a conclusion.

**How to get results sooner**: rotating the foods evenly helps more than a different algorithm. In simulation with the same 100 meals, the correlation for the ingredient ranking rose from 0.41 with habitual feeding to 0.56. Letting the algorithm pick the "most informative" food gave 0.54, which is no better, so only simple rotation is used. Suggestions while collecting data already follow rotation, and no other change to feeding is asked for.

## Survey of existing solutions

GitHub and journals were searched on 2026-12-25. Conclusion: **no existing project that goes from household feeding records to a cat's tastes was found, but there are mature general statistical methods and software that cover exactly these three questions.** Part C follows those methods. It is not invented here.

**Matched to the three questions**

| Need | Mature method | Existing software |
| --- | --- | --- |
| A finished meal only tells us "at least" | Censored regression (Tobin 1958); the version for repeated records of the same subject is the censored mixed model (Vaida & Liu 2009, 10.1198/jcgs.2009.07130) | brms in R: `cens()` |
| 1. Which cans it likes, with amount, combination and slot removed | Mixed model: all effects estimated together | brms; Bambi in Python |
| 2. Several ingredients in one can | Multiple membership model, weighted by share (Browne et al. 2001) | brms: `mm(..., weights = ...)`. Not supported in Bambi yet (issue 569 is open) |
| 3. Appetite differs by meal, did this one go well | Estimate how much it would have eaten, then look at the gap. Livestock research does this for each pig's feed intake (Nguyen-Ba et al. 2020, 10.1017/s1751731119001976); residual feed intake in cattle follows the same idea (Koch et al. 1963, 10.2527/jas1963.222486x) | The same model's prediction |

**The closest match is brms** (Bürkner 2017, 10.18637/jss.v080.i01; GPL-2.0, still maintained): it has both censoring and weighted multiple membership. A sketch, which **has not been run**:

```r
eaten | cens(finished) ~ slot + hours + topper +
  (1 | can) + (1 | mm(ing1, ing2, ing3, weights = cbind(w1, w2, w3)))
```

**How it is used**: the backend runs the same kind of model directly in Python (NumPy, SciPy). It does not depend on brms or need R. brms is only an optional check, and the app can ship without it.

- brms needs R and Stan on the server and would recalculate every cat every day, which is heavy and slow. The model itself is the same, and an earlier test with full Bayesian sampling showed no difference in accuracy.
- Check already done: the same formula was solved independently with SciPy's general optimizer for 20 simulated cats, and differed from our own solver by at most 0.024 points (100 = a usual meal). This shows the solver is right. Whether the formula suits real cats has to wait for real data.

**None of the existing cat food trackers covers these three points**

| Project | What it records | How it decides what the cat likes |
| --- | --- | --- |
| GitHub: moses332/cat-food-tracker | Each can served and a 5-level reaction entered by a person | Statistics of those ratings |
| GitHub: RaoulHolzer/cat-food-tracker (MIT) | How much was served and when | Does not |
| Nom or Not (web) | Ate it / tasted it / refused | Counts and rankings |
| PickiPet (App Store) | Love / bored / hate, entered by a person | Uses those ratings directly |

None of their descriptions mentions working it out from how much was served and left, or separating ingredients.

**Sources one by one**

| Source | What it contains | How it is used |
| --- | --- | --- |
| Aldrich & Koppel 2015, review of pet food palatability assessment (PMC4494336) | One-bowl tests compare the amount eaten; two-bowl tests use the share eaten and swap sides; enough food must be served so that finishing does not limit the result | Based on the absolute amount. Two bowls are not used, because each meal is one bowl |
| van der Vyver et al. 2026, contradictions in cat food palatability research (10.3390/ani16172721) | The amount eaten also depends on hunger, health and surroundings, so it is not the same as tasting good | The model removes effects such as time since the last meal, and unhealthy days are excluded |
| Takahashi et al. 2026 (10.1016/j.physbeh.2026.115328) | 12 cats given the same food repeatedly ate less and less, and recovered when the food changed | Supports cooldown and rotation. The interval in the experiment was 10 minutes, so it does not prove the same over days or weeks |
| Tobin 1958 (10.2307/1907382) | Regression when data is cut off by a limit | The core of C1 |
| Browne et al. 2001 (10.1177/1471082x0100100202) | Multiple membership models: one object belongs to several groups | Separating ingredients in C1a |
| Green & Srinivasan 1978 (10.1086/208721) | Conjoint analysis: inferring the effect of each attribute from overall preference | The idea behind C1a |
| Robins 1986 (10.1016/0270-0255(86)90088-6) | Standardization: comparing under the same conditions | Removing the food effect in C6 |
| Hoerl & Kennard 1970 (10.1080/00401706.1970.10488634) | Ridge regression: stable estimates when factors often appear together | C1, C1a |
| Russo et al. 2018 (10.1561/2200000070) | Tutorial on Thompson sampling | D1 |
| GitHub: Willkons/FlavorFetch | The closest pet taste app: manual "love / like / neutral / dislike", summarized by brand, flavour and ingredient | Does not consider the amount served or finishing, not used |
| GitHub: bambinos/bambi (MIT) | Bayesian hierarchical regression with censored data | Used to check our own C1 during development; heavy dependencies, not put on the server |
| GitHub: bayesianbandits (MIT), david-cortes/contextualbandits (BSD-2), fidelity/mabwiser (Apache-2.0) | Ready-made Thompson sampling libraries | We only need one draw from a normal distribution, which takes a few lines, so they are not added |
| Cragg 1971 (10.2307/1909582) | Two-part model: whether to buy and how much to buy are separate | In C1, whether it eats and how much it eats are separate |
| Becques et al. 2014 (10.1016/j.applanim.2014.07.003) | 17 cats: they ate more of the tastier food, but **how soon they started and how fast they ate did not differ**; they sniffed for a shorter time on the first two visits | "Rushes to eat" and "eats fast" are not used as signs of liking. Sniffing time needs video to measure, so it is not used either |
| Croston 1972 (10.1057/jors.1972.50), Syntetos & Boylan 2005 (10.1016/j.ijforecast.2004.10.001), Teunter et al. 2011 (10.1016/j.ejor.2011.05.018) | Forecasting intermittent use, common in warehouses and retail | Teunter's method (TSB) was tried for A9 and was not more accurate |
| GitHub: grocy/grocy (MIT) | The most mature open source household stock project | None of its code is used. We calculate from the actual records of each meal, not from its consumption log |

No study using a Tobit model for single meals of cats was found. This applies a mature method to a new setting, and has to be checked with our own data.

## Simulation checks

These checks use made-up cats, not real data. The real effect can only be seen after the M3 trial.

**The sections use different settings, so their numbers cannot be compared with each other**, only within one table. For how accurate it is likely to be in practice, see only "The three questions together" below.

### The three questions together

Setting: 3 meals a day with different appetite; dry food mixed with the can in over 30% of meals; toppers added more often to less liked food; portions varying by 20%; appetite going up and down by day; 1–3 ingredients per can; one habitual can per slot. Only the amount of each food served and the total leftover are known. Each row has 60–120 cats. Time weights are not included, so results are slightly better than in practice. For how long results take, see the table in F1. These simulations gave ingredients shares by order. With equal shares, ingredient results come slightly later.

**1. Cans** ("said" = share of all cans, "right" = correct direction among those said)

| Data | Meals finished | Likes / dislikes: said / right | Probably: said / right | Plain average eaten share, always says something: right |
| --- | --- | --- | --- | --- |
| 90 meals, 6 cans | 41% | 40% / 99% | 21% / 88% | 74% |
| 90 meals, 10 cans | 41% | 31% / 97% | 19% / 87% | 66% |
| 90 meals, 10 cans | 70% | 22% / 93% | 22% / 84% | 64% |
| 180 meals, 10 cans | 42% | 45% / 97% | 20% / 84% | 72% |
| 180 meals, 10 cans | 69% | 37% / 95% | 21% / 82% | 66% |
| 360 meals, 15 cans | 42% | 53% / 99% | 18% / 88% | 77% |

**2. Ingredients** (8 ingredients in 3 categories)

| Data | Meals finished | Ingredient: said / right | Probably: said / right | Category: said / right |
| --- | --- | --- | --- | --- |
| 90 meals, 10 cans | 41% | 12% / 96% | 14% / 83% | 19% / 97% |
| 180 meals, 10 cans | 42% | 14% / 97% | 17% / 89% | 25% / 97% |
| 180 meals, 10 cans | 69% | 11% / 99% | 19% / 88% | 22% / 98% |
| 360 meals, 15 cans | 42% | 29% / 96% | 20% / 85% | 41% / 100% |
| 360 meals, 15 cans | 68% | 26% / 98% | 21% / 83% | 41% / 96% |

Ingredients are the hardest of the three. They depend on comparing different cans, so the number of cans tried matters more than the number of meals.

**3. This meal** (finding meals that are at least 20% below the usual meal in the same slot)

| Method | 40% of meals finished: right when it says poor / found | 70% finished: right when it says poor / found |
| --- | --- | --- |
| Eaten share < 80% only | 70% / 88% | 92% / 62% |
| Compared with the whole-day average, ignoring slots | 88% / 73% | 69% / 56% |
| **Compared with the usual meal in the same slot (used)** | **99% / 90%** | **99% / 77%** |

- "Right" is high here because the amount eaten is visible whenever something is left. The hard part is only how well the usual meal is estimated.
- The ones missed are mostly small portions that were finished. How much the cat wanted cannot be seen, so they are shown as "Finished, normal".

### Comparing methods under ideal conditions

The made-up data follows the same assumptions as the C1 model, which favours C1.

Setting: 8 foods with different wanted amounts, about half the meals finished, a different habitual amount for each food, 300 cats each. The numbers are the correlation between the estimated and true ranking (closer to 1 is better) / how often the favourite is found.

| Method | 40 meals | 100 meals | 200 meals |
| --- | --- | --- | --- |
| Average eaten share | 0.58 / 35% | 0.69 / 41% | 0.72 / 56% |
| Average amount eaten | 0.52 / 32% | 0.60 / 37% | 0.64 / 34% |
| Fractional regression | 0.58 / 30% | 0.68 / 36% | 0.72 / 56% |
| Fractional regression + amount served | 0.65 / 38% | 0.80 / 51% | 0.86 / 64% |
| **Censored regression (used)** | **0.71 / 44%** | **0.85 / 65%** | **0.91 / 71%** |

The absolute amount alone is the worst, because a finished meal hides how much more was wanted. So the absolute amount is the basis, but it must be corrected for whether the food was finished. When the same amount is served every time, the methods differ little (0.66–0.71).

### Separating ingredients

Setting: 6 ingredients, 1–3 per can, random true shares (this simulation gave shares by order; they are now equal, so results come slightly later), toppers added more often to less liked food, 120 cats each. There is no category level here. For results with categories, see "Compared with other methods".

| Data | Plain average: finds the favourite ingredient | Model: finds the favourite ingredient | Ingredients the model dares to judge | Of those, wrong direction |
| --- | --- | --- | --- | --- |
| 100 meals, 8 cans | 37% | 47% | 12% | 2% |
| 200 meals, 8 cans | 22% | 42% | 13% | 2% |
| 200 meals, 16 cans | 38% | 61% | 28% | 3% |
| 400 meals, 16 cans | 42% | 62% | 35% | 2% |

- A plain average by main ingredient gets even "above or below average" wrong for about a third of ingredients.
- The number of cans tried matters more than the number of meals: with 8 cans, going from 100 to 200 meals brings almost no improvement.
- Most ingredients will show "can't tell yet". That is a limit of the data. What is said is mostly reliable.

### Separating meal slots

Setting: 3 meals, 9 foods, and each slot has a kind of food it favours. "Mixed" is the share of meals replaced at random by any food. 120 cats each, 90 meals.

| Mixed | No real difference, but one is reported: plain average | Same: food effect removed | A real difference is reported: food effect removed |
| --- | --- | --- | --- |
| 100% | 14% | 12% | 70% |
| 30% | 62% | 13% | 58% |
| 10% | 79% | 3% | 33% |
| 0% (each slot always has one kind) | 75% | 0% | 0% |

- A plain average mistakes "the food at lunch is good" for "lunch goes well".
- At 0% the model never makes a false claim, but can never say anything either. With only about 10% of meals mixed, answers start to appear. With 270 meals and 10% mixed, it reports 64%.

### Compared with other methods

The question was whether a better algorithm exists, so methods from statistics, econometrics and machine learning were put through the same simulation. This one deliberately includes conditions unfavourable to C1: occasional refusals for no reason, appetite going up and down, extreme values, boredom from repetition, and habitual feeding. Setting: 200 meals, 12 foods, 8 ingredients in 3 categories, 2 groups of 50 cats per case.

To be fair, the machine learning methods got the same correction for finished meals and the same two-part treatment. The numbers are the correlation between the estimated and true ranking, averaged over both groups:

| Method | Food ranking: random refusals | Food ranking: refuses disliked food more | Ingredient ranking: random refusals | Ingredient ranking: refuses disliked food more |
| --- | --- | --- | --- | --- |
| One part: refusals also go into the censored regression | 0.67 | 0.74 | 0.52 | 0.57 |
| **Two parts + censored regression (used)** | **0.79** | **0.80** | **0.58** | **0.62** |
| Random forest | 0.71 | 0.72 | 0.51 | 0.52 |
| Gradient boosting | 0.72 | 0.73 | 0.52 | 0.50 |

Also tried separately (200 meals):

| Method | Result | Decision |
| --- | --- | --- |
| Ignoring finished meals (least squares, Lasso, Gaussian process) | Food ranking 0.53–0.69, all worse than censored regression | Not used. **Handling finished meals matters more than which model is chosen** |
| Empirical Bayes (MacKay 1992): learning the penalty from data | No difference from a fixed penalty | Not used, a fixed value is simpler |
| Adding an "appetite that day" term | No clear difference | Not used; to be looked at again with real data |

Ruled out by their properties, without simulation:

| Method | Why not |
| --- | --- |
| Double machine learning (Chernozhukov et al., 10.3386/w23564; the EconML and DoubleML libraries) | Suited to large data with many confounders. We have a few hundred records per cat and all factors are known, so putting them in the regression is enough |
| BART, TabPFN, deep learning | More flexible but also more dependent on data size, and it is hard to explain to users "why it says the cat likes tuna". A simulation study of medical prediction found that random forests and neural networks may need over 10 times as much data per variable as traditional methods to become stable (van der Ploeg et al. 2014, 10.1186/1471-2288-14-137) |
| Full Bayesian sampling (PyMC, Stan, Bambi) | The same model with a more exact error, but heavy and slow. Used for checks during development, not put on the server |
| Bayesian experimental design (Chaloner & Verdinelli 1995, 10.1214/ss/1177009939; adaptive N-of-1 design, arXiv:1911.00878) | A useful idea, but no better than simple rotation in simulation |

**How accurate ingredients can get**: at 200 meals even the best method finds the single favourite ingredient only 34%–46% of the time (1 out of 8; guessing gives 13%). So the app focuses on "a few foods it likes" and "categories", and names an ingredient only when the interval is narrow enough.

### How far from the upper limit

Setting: 10 foods, one bowl per meal, with occasional refusals, appetite going up and down, and boredom from repetition. Each row has 100–700 cats. The numbers are the ranking correlation / how often the favourite is found (guessing gives 10%). The "upper limit" assumes we even knew how much the cat really wanted at the meals it finished. Any algorithm using only these records will hardly beat it.

| Meals | Finished | Average eaten share | **Algorithm used** | Upper limit |
| --- | --- | --- | --- | --- |
| 40 | About 67% | 0.30 / 18% | **0.44 / 30%** | 0.62 / 40% |
| 100 | About 38% | 0.47 / 24% | **0.77 / 49%** | 0.81 / 61% |
| 100 | About 70% | 0.35 / 23% | **0.65 / 40%** | 0.81 / 63% |
| 100 | 79% | 0.31 / 22% | **0.55 / 31%** | 0.77 / 50% |
| 200 | About 70% | 0.46 / 23% | **0.73 / 39%** | 0.86 / 68% |

- For cats that leave food it is already close to the limit, and another algorithm has little room to improve.
- Cats that finish almost every meal are further from the limit. What is missing is the information in the finished meals, not the algorithm.
- Full Bayesian sampling, and adding "appetite that day" and "repetition" terms, were also tried: within 0.03 of the algorithm used, so not adopted.
- **Asking a person to tap "likes / neutral / dislikes" at every meal**: with 70% finished and 100 meals, someone who reads the cat well raises it from 0.64 to 0.81. Someone who only looks at whether it was finished lowers it to 0.53. We cannot tell which kind of person it is, so this is not used, and nothing is asked at pickup.
- **Keeping the daily total and serving one meal more and two meals less in turn**: about 0.03 better on average. Not worth changing how the cat is fed, so not used.

### Stock forecast

How many days of actual records are enough. Each cell has 400 runs. "Error" is how far the predicted days left are from the truth (median), and "covered" is how often the truth lies between earliest and latest (target 80%).

| Use | 7 days of records | 14 days | 21 days | 28 days |
| --- | --- | --- | --- | --- |
| Dry food, fixed daily amount | 4%, covered 86% | 4%, 86% | 4%, 92% | 4%, 92% |
| Total cans | 8%, covered 54% | 8%, 72% | 9%, 80% | 8%, 86% |
| A single can product, 4 in rotation | 40% | 38% | 31%, 90% | 30%, 90% |
| Treats, given when remembered | 47% | 44% | 36%, 78% | 36%, 80% |

- 7 days are enough for "about" with dry food and total cans, but the range for total cans is only reliable after 21 days.
- A single can product and treats still have an error of over 30% after 4 weeks. Their use is random by nature, so a range is shown and total cans come first.

When use suddenly rises by 40% (for example, one more cat), the error in use per day (median, 300 runs):

| Use | 7 days after the change: 28-day average only | Change detected | 14 days: 28-day average only | Change detected |
| --- | --- | --- | --- | --- |
| Dry food | 21% | **10%** | 14% | **6%** |
| Total cans | 21% | **5%** | 14% | **5%** |
| A single can product | 22% | 22% | 18% | 19% |
| Treats | 25% | 27% | 22% | 27% |

When use has not changed, detection is occasionally wrong (about 0.2 times in 88 days for dry food and 0.5 times for total cans), but the error rises by at most 1 percentage point.

- TSB, used in warehouse forecasting, and exponential weighting were also tried. They were about the same as the 28-day average, so they are not used.

## Parameters to decide

| No. | Item | Suggestion | If not changed |
| --- | --- | --- | --- |
| 1 | C0 uses censored regression | Adopt | Serving a lot is taken as dislike |
| 2 | C3 boredom threshold | 2.5 standard errors, 20% drop, two weeks in a row | Almost every cat gets a false alert |
| 3 | B2 less play | 7 days against the previous 28, below 70% and over 3 standard errors | Normal variation often triggers it |
| 4 | B2 minimum baseline days | 7 of 14 days, 4 of 7 days, 21 of 28 days | False alerts at the start |
| 5 | B2 minimum difference in urine clumps | At least 2 | Going from 1 to 2 triggers |
| 6 | B1 "close to 0" | Ate ≤ 5% | The rule cannot be written |
| 7 | C2 limits for well, normal and poor | 120 and 80; finished and ≥ 100 counts as well | The rule cannot be written |
| 8 | C1, C1a limits for "likes" and "probably" | 1.4 and 0.85 standard errors | The rule cannot be written |
| 9 | C5 several toys in one play | Weight shared equally | The amount of data is overstated |
| 10 | D2 "rejected" | Ate < 20% | The rule cannot be written |
| 11 | A11, C6, E1 minimums for display | 2 toys per brand; 90% of one kind; 4 valid days per period; within 5% counts as the same | Conclusions from tiny samples |
| 12 | D1 size of the cooldown | 30 points | Too small repeats the same item, too large hides preferences |
| 13 | F1 start condition for preferences | 40 meals for food; 20 records for toys | Conclusions too early |
| 14 | C1a ingredient shares | Equal (decided) | Packaging gives no ratio, so nothing can be calculated |
| 15 | C6 limit for "cannot be separated" | Remaining uncertainty > 60% | Unfounded conclusions |
| 16 | F1 start conditions for ingredients and slots | 100 meals and 6 main foods; 90 meals | Conclusions too early |
| 17 | D1 multiplies by (1 − refusal rate) | Adopt | Foods it often refuses keep being suggested |
| 18 | C1 standard for coaxing that "works" | 20% more eaten, at least 3 times | The rule cannot be written |
| 19 | C2 records needed in a slot before the model starts | 5 | Random ratings in the first days |
| 20 | Time of the next meal after an extra meal | Not moved by default, can be changed on save | Interval meals would not know where to count from |
| 22 | A9 when forecasts start | Dry food and total cans 7 days, range 21 days; single products and treats 28 days | Unreliable numbers too early |
| 23 | A9 delivery days | 5 by default, adjustable per product | Reminders too early or too late |
| 24 | C0 half-life of old records | 90 days (decided) | With 21 days, conclusions stop increasing after about 2 months |
| 25 | A9 limit for a change in use | Over 15% and over 3 standard errors | Buying too late for about 3 weeks after adding a cat |
