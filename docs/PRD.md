# Pet care app PRD (sister app of stock\_manager)

English · [简体中文](PRD.zh-CN.md)

Last updated: 2026-12-25 (version 4)

## Overview and goals

A standalone iPhone app (working name "Pet Manager"). The MVP serves cats only. It keeps in one place, shared by the whole family, what a cat ate and how much, what it played with, what it left in the litter box and how it was doing that day, plus the stock of food, cans (including frozen halves), treats, toys and medicine. The app reminds people when to feed, pick up the bowl and record, tells them to contact a vet when something stays abnormal, and makes weekly and monthly reports automatically.

Problems to solve:

- **Hard to say whether it ate well:** a meal is often a main food plus toppers (can + goat milk + freeze-dried food). Record by meal, then use statistics to tell whether the main food is good or the topper did the work.
- **Favourites get boring and disliked food is forgotten:** suggest what to serve next and what to play with today. Things eaten or played with recently cool down first, and disliked ones are retried at a suitable time.
- **Opened cans and frozen halves get out of hand:** record where each opened, chilled or frozen part went, suggest frozen ones first, and do not serve the same can twice in a row.
- **Forgetting to record:** active reminders for feeding, pickup, how much was eaten, the litter box and the daily memo.
- **Problems found late:** immediate alerts, with limits from veterinary sources, for not eating at all, no poop, difficulty urinating and so on. Also alerts when energy, appetite, litter box or play keep getting worse.
- **No data to show the vet:** export a PDF in one tap for a visit. Weekly and monthly reports are automatic and separate.

Out of scope: diagnosis or treatment advice, dose calculation (only what the vet prescribed is recorded), a shop, social features.

Success criteria (MVP used at home for 4 weeks):

- At least 90% of daily meals, litter box events and memos are recorded, including those added after a reminder.
- No opened can ever passes its storage limit unfinished without a reminder.
- The weekly report shows at a glance which food and which toy were most popular that week.

## Decisions made

| Item | Decision | Effect on the PRD |
| --- | --- | --- |
| Repository | A separate new repository, project name pet\_manager | Created; shared code is copied from stock\_manager |
| Accounts | Same account and password as stock\_manager | The new app signs in with a stock\_manager account |
| Households | Same design as stock\_manager: everyone has a personal space, plus the households they join. Households can be imported from stock\_manager or created new | Importing is only a convenience: names and members are read once, then each app stores its own. Removing members, leaving and deleting are not linked |
| Species | Cats only in the MVP | Standards, thresholds and calculations are for cats only. The data keeps a species field. Outings are designed so dogs can be added later, but dog profiles are not open in the MVP |
| Standards | Only industry standards or authoritative journals, cross-checked, with sources | Every value has at least two independent sources. Values without two sources are marked "design parameter" and their defaults can be changed |
| Work split | Backend and iOS are built separately, with the API agreed first | The backend covers the API, statistics and suggestions, reports and PDFs, and the reminder plan |
| Push | No paid Apple developer account for now | All reminders are local notifications. Data still syncs through the server. Catch-up reminders ring on every family member's phone |
| Server | One server only | When stock\_manager is down the pet app cannot sync either. This is a known limitation, covered by the offline queue |
| Onboarding | Collect the necessary information on first use | Defaults are only used for skipped items, and everything can be changed in Settings later |
| Feeding plan | The number of meals, their names and times are all custom. Each meal can use a fixed time or a number of hours after the previous one, mixed freely, with one-time changes | Tags attach to the meal you named, not to a clock time |
| Day boundary | 4 a.m. by default, adjustable | Treat share, memo, daily statistics and catch-up reminders all switch at this time |
| No same can twice in a row | The same can product is not served at two meals in a row, whether or not it comes from the same can. This comes before "about to expire" | Chilled or frozen portions kept too long get their own reminder |
| Freezer limit | 3 days by default, adjustable | Design parameter |
| Default times | Litter box not recorded 21:00, memo 21:30 | Both can be changed |
| Report time | Made at the day boundary (4 a.m. by default) after a week or month ends | Follows the boundary you set, so the whole period is covered. Later additions update the report, which says what changed |
| Do Not Disturb | Off by default. When on, it only delays catch-up reminders | Feeding, medicine and urgent alerts are always on time |
| Urgent alerts | Shown as soon as they are found | See "Reminders and health alerts" |
| Water | Centred on water changes: record them and be reminded | The amount drunk is optional and only for the household, not per cat |
| Play | Several toys can be recorded at once, each with its own engagement | Engagement is stored per toy |
| Added features | Vomiting and hairballs, vet visits, food transitions, weighing while holding the cat, full litter changes, CSV export, monthly spending, main ingredients of cans | See "Functional requirements" |
| New in version 4 | Automatic feeders, bowl weight, per-meal analysis, assisted water and food, health plan (extended from the medicine plan), outings, retiring toys | See F7, F10, F15, F20, F21 and "Which meal goes best" |
| Automatic feeders | Every serving has some error, which cannot be fixed without our own hardware | Recorded at the fixed value you set, labelled "estimate", and explained during setup |
| PDF language | Follows the app language by default, can be switched on the PDF preview page | — |
| Name and logo | Decided after the MVP | — |

## Use cases

The first users are households where two people take turns caring for a cat, using iPhones. Later come households with several cats, and owners whose cats have chronic illnesses and need long-term medicine and regular vet visits.

| Situation | Trouble today | What the app does |
| --- | --- | --- |
| Lunch time | Not sure which can to open, with a half can in the fridge and a few portions in the freezer | Reminds "12:00 lunch", puts frozen portions first, leaves out the can from the previous meal, and lists only food tagged for lunch |
| Several things in one meal | A can, goat milk and freeze-dried food together, and later no one can say which one was good | Records one meal with several components, how much of each was served and how much was left in total, with photos |
| A can not finished | No memory of whether the rest is chilled or frozen, or when it was opened | On opening, choose "40 g this meal, 20 g in the fridge, 2 frozen portions of 15 g", with a reminder before the chilled part expires |
| Picking up the bowl | Wet food left out too long is unhygienic, and pickup gets forgotten | Reminds "Time to pick up the bowl", and the leftover is recorded at the same time |
| Playing | Always the same wand toy, and the cat loses interest | "What to play with today" cools down recent toys, and records how long and how well it went |
| Cleaning the litter box | How many times and what it looked like is forgotten in days | Record poop and urine clumps in one tap, choose a fecal score, add photos, with a reminder in the evening if nothing is recorded |
| Before bed | Nowhere to note how the day went | An evening reminder for the daily memo: energy, appetite, litter box and play each get a level, plus text and photos |
| Monday morning | No one sums up last week | An automatic weekly report: best and worst food, most popular toy, litter box and water trends, abnormal alerts |
| Vet follow-up | No answer to "how has it been eating, drinking and going to the toilet" | Export a vet PDF of the last 30 days |

## Scope: MVP and later

The MVP contains all the records, reminders and suggestions below. There is no Apple developer account yet, so all reminders are local notifications. Server push comes once there is an account.

| Module | MVP (v0.1) | v0.2 and later |
| --- | --- | --- |
| Onboarding | Cats, feeding plan, usual food, who gets reminders, memo and litter check times | — |
| Cat profile and weight | Several cats, birthday, neutered or not, weight curve, weighing while holding the cat | Body condition score (BCS), dogs |
| Feeding plan | Fixed time or interval per meal, mixed freely, one-time changes, extra meals at any time | — |
| Meals | Several components (main food + toppers), amount served, leftover, pickup, photos, protection against feeding twice | Import from smart feeders and bowls |
| Automatic feeders and free-feeding bowls | Feeders recorded at fixed grams per portion; free-feeding bowls record refills and daily weighing; leftover by bowl weight is optional | Import from smart feeders and bowls |
| Cans and freezing | Splitting an opened can, thawing, reminders for portions chilled or frozen too long, frozen first | — |
| Treats and toppers | Records, with reminders by calorie share for foods that are not 総合栄養食 (complete food) | — |
| Stock | Food, cans, toppers, treats, litter, toys, medicine; main ingredients, complete food label, price, expiry date, shopping list | Barcode scanning |
| Food transition | Old and new share by day, can be extended | — |
| Play and toys | Several toys at once, engagement for each, photos; retiring toys, usage statistics, filter by brand | Video |
| Litter box | Fecal score, urine clumps, abnormal signs, photos | Automatic photo recognition, smart litter box import |
| Vomiting and hairballs | Time, type, photos, linked with the meal before it | Automatic photo recognition |
| Water and water changes | Water change records and reminders; the amount drunk is optional and for the household only | Smart water bowl import |
| Daily memo | One level each for energy / appetite / litter box / play + text + photos | — |
| Preferences and suggestions | Manual tags + automatic ratings (considering toppers, ingredients and trends), which meal goes best, handling of too little data, suggestions, cooldown and retries for food and toys | — |
| Assisted water and food | Recorded separately, not mixed with water changes and ordinary meals | — |
| Health plan | Plans, records and reminders for medicine, eye drops, deworming, vaccines, checkups, teeth brushing, ear cleaning and baths; medicine stock and expiry, protection against double doses | Prescription attachments |
| Outings | Time, duration, memo, optional distance, photos; poop and pee on the way sync to the litter box records | Dog profiles and standards, automatic route recording |
| Vet visits | Date, diagnosis, prescribed medicine, follow-up date and reminder | — |
| Litter | Full change reminders, litter use | — |
| Reminders | Local notifications | Server push (needs a developer account), Apple Watch |
| Reports and export | Weekly, monthly, vet PDF, monthly spending, raw CSV data | Send directly to the clinic |
| Photos | Every record can have photos | — |

Not in the MVP: dog profiles and health standards, hardware import, AI recognition, Android.

## Functional requirements

Each feature has a user story and acceptance criteria that can be turned into issues directly. Numbers marked "design parameter" have no two independent authoritative sources. They are defaults in Settings and can be changed. For numbers with sources, see "Standards and sources".

### F0 Households, several cats, photos, offline

As a member of the family, I want to share one set of records with everyone, see who made each record, and be able to add photos to all of them.

- Sign in with a stock\_manager account. The first sign-in creates a "personal space" only you can see. You can also join or create several households. A space can have several cats. Spaces are switched at the top of the screen.

**Importing households from stock\_manager**

- On first sign-in, list the households you belong to in stock\_manager. **Ask before opening any of them, never open one automatically.** You can tick one or more, skip importing and use only the personal space, or create a new household. Skipped ones can be imported later in Settings.
- Opening one creates a household with the same name in the pet app. You are its creator, and only you may remove members.
- Then ask whether to invite the other members of that household, who can be ticked. When they sign in to the pet app they see "Lin invited you to join" and choose to join or decline. No one is added automatically. There is no server push for now, so a text to forward is provided as well.
- If another member has already opened this household, it is not created again. With an invitation you can join directly. Without one it says "Lin has already opened this, ask them to invite you". If two people open it at the same moment, only the first succeeds and the other sees the same message.
- Only the household name and the members' names and colours are read, with no stock or recipes. **After that the two are completely separate**: renaming, removing members, leaving and deleting only affect the current app. Being removed from one does not affect the other.
- If reading from stock\_manager fails, enter the personal space as usual and suggest importing later.
- The rules for removing members, leaving and passing on permissions are the same as in stock\_manager: when the creator leaves, the right to remove members passes to whoever joined first. When the last person leaves, the household and its records are deleted. No one can be invited to a personal space, and it cannot be left.
- Removing a member requires your own password, as in stock\_manager. The app gives the password directly to stock\_manager for checking. The pet backend only receives a confirmation that is valid for 5 minutes (see "How shared accounts work").
- Old invitations cannot be used to come back. When someone joins in any way, the invitations sent to them for that household end. When someone leaves or is removed, the unused codes they created also end. A code created by someone else works for anyone who has it, so after removing a member the app offers to review the unused codes.
- If a name is already taken when someone joins, a number is added, such as "Lin（2）". If someone joins at the moment the last person confirms leaving, the household is not deleted and that person just leaves.

**Records**

- Every write records the member and time, and goes into the activity feed. A cat that has died or been rehomed can be archived: all reminders stop and the history stays.
- Every record (meals, treats, play, poop, urine clumps, vomiting, water changes, assisted water and food, memo, weight, health plan, vet visits, outings, stock) can have 0–9 photos. Photos are reduced to 2048 px on the long side before upload. Originals are not uploaded.
- Offline writes go into a local queue with an idempotency key and are sent in order once online. Photos continue uploading in the background, and a failure does not affect the text record.
- Any photo can be starred. The star is shared by the whole family, and weekly and monthly reports use starred photos first.
- A day starts at 4:00 a.m. household time and can be changed to another hour in Settings. Treat share, memo, daily statistics, catch-up reminders such as the one at 21:00, and report dates all use this boundary. A snack at 2 a.m. counts as the day before.

### F1 Onboarding

As a first-time user, I want to tell the app about my home at the start, so I don't have to look for settings later.

- Order: sign in → choose households (import from stock\_manager, accept an invitation, create new, or personal space only) → invite other members → add cats (name, sex, birthday or approximate age, neutered or not, weight) → feeding (how many meals a day, what each is called, fixed time or hours after the previous one) → usual food (dry food, cans, toppers, with main ingredients, whether it is complete food, and for which meals) → who gets reminders → memo and litter check times → allow notifications → explain which analyses need how long to collect data.
- Every step can be skipped. Defaults are used only for skipped items, and the Today page keeps a to-do such as "Feeding plan not set".
- People joining an existing household skip the cat and feeding steps and only set their own reminders.
- Everything entered here can be changed later in Settings.

### F2 Cat profile and weight

- Profile: name, breed, sex, birthday or approximate age, neutered or not, picture, usual clinic, known allergies and chronic illnesses (free text).
- Weight is stored in grams. Several entries a day are allowed, and the curve uses the last one of each day.
- Weighing while holding the cat: weigh the person with the cat, then the person alone, and the app calculates the difference. The person's weight is used only for this calculation and not saved.
- Clearly unreasonable values (such as 40 kg) need a second confirmation. They are not rejected outright.

### F3 Stock

As the person who does the shopping, I want to know how much of everything is left, how many days it will last and when it expires.

- Kinds: dry food, cans / wet food, toppers (goat milk, freeze-dried food, broth packs and so on), treats, litter, toys, medicine, other. One stock entry = one batch, using stock\_manager's items structure.
- Extra fields for food: net weight per unit (e.g. 1 can = 70 g), calories (kcal / 100 g, the metabolizable energy on the package), moisture (%), main ingredients, whether it is complete food, price.
- Main ingredients: several can be chosen from a common list (chicken, turkey, duck, beef, lamb, pork, venison, rabbit, tuna, bonito, salmon, white fish, shrimp, crab, egg, other). Only choose which ingredients it has. No order or percentage is needed. Preference analysis is summarized by ingredient, such as "Likes fish, eats less beef".
- Complete food: packages saying 総合栄養食 or "complete and balanced" are marked complete. Those saying 一般食, 副食, 栄養補完食, おやつ or 間食, and those saying nothing, are marked "other". Toppers and treats are "other" by default. Calories of "other" foods count towards the treat limit (see F8).
- Meal tags attach to a food or a kind of food and point to the meal you named (e.g. "Cans: lunch"), not to a clock time. When both exist, the single food wins. Suggestions and reminders only list what is allowed at this meal.
- Units are never converted implicitly (following stock\_manager's quantity.py). Feeding recorded in grams can only be deducted from stock counted in cans if the net weight per unit is filled in. Otherwise it is recorded without deduction, and the app asks for the weight.
- "Days left" is worked out by the system from actual records. You do not enter how much you normally serve. A range is given: "About 18 days, earliest 13, latest 24".
- Records have to build up first: dry food and total cans get "about" after 7 days and a range after 21. A single can product, treats and toppers get both after 4 weeks. Before that the app says how much longer, such as "No forecast yet. 3 of 7 days recorded, about 4 more days at the current pace". Medicine follows the health plan and litter follows the change interval, so they work as soon as those are set.
- When use of dry food or total cans clearly changes (one more cat, for example), the system notices by itself after about a week, uses only the records since the change, and writes "Being used faster than before".
- For cans, the total days left come first, then each product. A single product cannot be predicted precisely because of rotation.
- Time to buy: when the earliest run-out is within the delivery days (5 by default, adjustable per product, design parameter), it goes into today's to-dos with a suggested amount (based on "days to keep in stock", reduced if it cannot be used before expiry), and can be added to the shopping list in one tap. Items about to expire also go into the to-dos.
- When meals were not recorded, write "4 meals not recorded, there may actually be less". Nothing is deducted automatically. When a stock count changes the quantity, the difference counts as use, or choose "thrown away" or "given away". For the algorithm, see A9 in [algorithms.md](algorithms.md).
- When several people change a quantity at once, stock\_manager's expected\_quantity check applies, and a conflict returns 409.

### F4 Opening cans, chilling and freezing

As the person who opens a can, I want to record how it was split and where each part is, and be reminded which to use first at the next meal.

- When opening a can, choose the split: how much for this meal, how much in the fridge, and how many frozen portions of what size. The total cannot exceed the net weight. The difference is recorded as "thrown away".
- Each part is a "portion" with its source can (batch), place (fridge / freezer), weight and time stored.
- The limit for chilled portions is "3 days in the fridge after opening". After that they are marked "better thrown away", and choosing one for a meal needs a second confirmation.
- No two authoritative sources giving a storage time for freezing were found. The default is 3 days and can be changed in Settings (design parameter). One source says freezing affects taste and texture, so thawed portions carry a "thawed" mark in the preference statistics.
- Thawing: move a frozen portion to the fridge and treat it as chilled, with a design parameter as its limit (24 hours by default).
- The same can product is not served twice in a row, whether from the same opened can or a new one. This rule comes before "use what expires first": the product from the previous meal does not appear in this meal's suggestions. Choosing it by hand shows a note but is not blocked.
- Kept-too-long reminder: once a frozen or chilled portion has passed half its limit, the feeding reminder and stock page say "This portion has been frozen for 2 days, use it soon".
- Not-in-time reminder: if a chilled portion has to wait for the next allowed meal because of the no-repeat rule, and will have expired by then, the feeding reminder says directly "This can could be served at the next meal at the earliest, but will be past its fridge limit. Use it this meal or throw it away?" You decide. The app does not choose for you.

### F5 Feeding plan

- The number of meals, their names (breakfast, lunch, dinner, late snack and so on) and their reminders are set by you in onboarding or Settings, and can be changed any time. Changes take effect that day and do not affect old records.
- Each meal is set separately: a fixed time (such as 8:00) or a number of hours after the previous meal was served (such as 6). They can be mixed within a day, such as breakfast at 8:00 and lunch 5 hours after breakfast.
- One-time change: the feeding reminder and the Today page offer "Next meal in N hours". It applies once, then the plan returns to normal.
- Each meal can set: default kind of food, whether the bowl needs picking up, and the pickup time (1 hour for wet food by default, no pickup for dry food).
- Meals not recorded in the app, such as those from an automatic feeder, can be added in one tap as "fed as planned". How much was eaten is unknown for these. See F6.

- Each meal has a clear status: fed / not fed / not recorded yet. "Not fed" does not mean "did not eat", and even less "does not like it".
- "Not fed" can have a reason: forgot, cat asleep or away, a lot left from the previous meal, fasting required by the vet, other. A note can be added. After that there are no more reminders for this meal, and the family sees who recorded it.
- If the cat is fed after "not fed" was recorded, just record the meal and the status changes to "fed" automatically.

### F6 A meal

As the person feeding the cat, I want to record the several things in one meal together, and know afterwards how much was eaten.

- A meal = one or more cats + several components. Each component has: food (stock batch, portion or free text), role (main / topper), amount served and unit.
- Times: when served and when picked up. The leftover can be recorded for the whole meal (the usual case), or per component when they can be weighed separately.
- Eaten share = (total served − leftover) ÷ total served. With calorie data, kcal eaten are calculated too. When the leftover is for the whole meal, it is split across components by the share served, and statistics mark it as a split estimate.
- Stock is deducted by the amount served, not the amount eaten.
- Each meal is linked to the meal you named (such as "lunch"), to tell whether this meal has been fed.
- Adding something to coax the cat: if it does not eat, or eats little, tap "Add something to coax" on this meal and record what was added (freeze-dried food, treats, goat milk, broth and so on), how much, when, and **how much it had eaten before that**: choose "nothing / a little / about half / most", or enter the leftover weight. This can be skipped, and can be done several times in one meal.
- What was mixed in from the start is still a topper. Only what was added later is coaxing. The two are counted separately, because coaxing only happens when the cat does not want to eat. Mixing them would make freeze-dried food look as if it reduced eating.
- Coaxing food is deducted from stock as usual, and its calories count towards the treat and topper limit (F8).
- The screen shows "how much it ate by itself" and "how much it ate after coaxing" for this meal, and how many meals in recent weeks needed coaxing.
- Extra meals: an "extra meal" can be recorded at any time from the "+" menu or the Today page, without waiting for a planned time and without using up breakfast, lunch or dinner. It can be a full meal or a small amount. If only treats are given, record treats as usual (F8).
- Extra meals are deducted from stock and count towards the day's calories. Before saving, the app shows how much was eaten today and how far that is from the target. It warns above the target but does not block.
- By default an extra meal does not delay the next meal. If the next one is fed by interval, you can choose on save to count from the extra meal. If the cat ate at an extra meal, the "24 hours without eating" timer restarts too.
- An extra meal also counts as a meal for the rule against serving the same can twice in a row.
- The leftover can be entered as net weight, or with "Weigh with the bowl" on, as the total with the bowl, and the app subtracts the bowl weight (see F7).
- Protection against feeding twice: the day a meal belongs to is calculated from the day boundary and stored on save, so changing the boundary later does not affect old records. Extra meals and deleted records are not checked. If this meal has already been recorded for the same cat, saving shows "Lin already gave Mikan lunch at 8:03", with "Cancel" or "Record as extra meal". When offline, the check runs at the next sync, and the duplicate stays on the phone, marked for you to handle.
- Amount unknown: when several cats share a bowl and it is unclear who ate, when it was "fed as planned", or when the leftover has not been entered yet, this cat's intake at this meal is "unknown". Unknown meals do not trigger "not eating at all" or "eating less", only a reminder to fill in the leftover. They do not enter the preference estimate. Shared-bowl meals are recorded as "shared" and count towards the household's use.
- The leftover can be filled in later. If it is still missing after the set time, there is a reminder (see "Reminders and health alerts").
- A manual tag "likes / neutral / dislikes" can be set any time, on the whole meal or on one component.

### F7 Automatic feeders, free-feeding bowls and bowl weight

As someone who is out during the day and leaves a bowl of dry food, I want to know how much my cat actually eats in a day.

- A free-feeding bowl records which cats eat from it and what food is in it.
- Each refill records how many grams were added. Once a day at a fixed time (the day boundary by default, design parameter), weigh what is left.
- Eaten that day = leftover at the last weighing + food added since − leftover at this weighing. With only one cat it counts for that cat. With several it is recorded as "shared".
- On a day without weighing, the amount is unknown and handled as in F6. At the next weighing, the two days are combined into a daily average.
- Refills are deducted from stock by the amount added.

Automatic feeders:

- Each feeder records: what food it holds, about how many grams per portion, and how many portions per meal. Amount served = portions × grams per portion, and this number is used for records and stock.
- Setup explains once: "An automatic feeder does not always serve the same weight. The app uses the fixed value you enter, so there will be some error." After that, related numbers are labelled "estimate", with no repeated pop-ups.
- You enter the grams per portion. Optional calibration helps: serve 10 portions in a row, weigh the total and take the average. It also works without weighing. After changing the food, the app suggests checking again.
- If it serves by meal, it is recorded under that meal, and a missing leftover is handled as in F6. If not, only the day's total is recorded.

Bowl weight (optional):

- Settings has a "Weigh with the bowl" switch, off by default. When off, the net leftover is entered directly and nothing about bowl weight appears.
- When on, record each bowl's empty weight once. At pickup or when weighing a free-feeding bowl, weigh it with the bowl and enter the total. Leftover = total − empty bowl.
- If the total is less than the empty bowl, the app asks you to check and never saves a negative number. Changing an empty bowl weight only affects later records.

### F8 Treats and foods that are not complete

- Treats are recorded separately: which treat, how much, when, who gave it, photos.
- When calories of "other" foods that day (treats, plus toppers and side food not marked complete, see F3) ÷ the day's target calories reach 10%, warn "Treats and toppers have reached today's limit". There is a notice at 8% (8% is a design parameter). The target comes from the calculator or the vet's value.
- Counting toppers towards the limit is inferred from VCA's "the other 90% of calories should come from a complete and balanced main food". It can be turned off in Settings to count treats only.
- Items without calories are left out of the calculation, and the app asks for them.

### F9 Food transition

- When changing from one main food to another, create a transition plan: old food, new food, number of days.
- 7 days by default: 25% new food on days 1–2, 50% on days 3–4, 75% on days 5–6, 100% on day 7 (see "Standards and sources").
- The feeding reminder and the meal page give the grams of each food for the day.
- On any day you can choose "slow down" to extend the current share for a few more days. If the cat eats less, has softer stool or vomits during this time, the app says "You can slow the transition down. If this continues, ask your vet".
- Meals during a transition carry a "transition" mark in the preference statistics.

### F10 Toys and play

As the person who plays with the cat, I want to record what we played with and how it went, learn which kinds it likes, and change toys next time.

- Toys are a kind of stock with a state (in use / put away / retired) and attributes: type (wand, feather, plush mouse, ball, laser, catnip / silver vine, puzzle feeder, box / tunnel, electric), motion (air / ground / still), and whether a person is needed.
- One play: which cat, start time, total duration, note, photos, plus one or more toys. Each toy gets its own engagement (ignored / touched it / played seriously / went wild).
- A toy can be tagged by hand as loves it / neutral / dislikes it. For automatic ratings, see "Preferences and suggestions".
- Type summary: engagement summarized by type and motion with one sentence of advice, such as "It is most engaged with feathers moving in the air and less interested in balls rolling on the ground", with the number of records.
- Retiring: record the date and reason (broken / lost / unsafe / not liked / other). Retired toys are no longer suggested, while history and statistics stay. The same product can be added to the shopping list in one tap, and retiring can be undone.
- Use: each toy shows how long it has been used (from first play to today or retirement), how many plays, total minutes of the plays it took part in, and average engagement. A play with several toys only has a total duration, so the app writes "took part in X minutes of play" and does not split it.
- Brand, price, purchase date and shop are optional. If filled in, toys can be filtered by brand, type and shop, and compared by time in use, number of plays, engagement and average cost per play. Missing values go under "not filled in".

### F11 Litter box

- Poop: time, number of pieces, fecal score (Purina 1–7 with pictures, 2 is ideal), abnormal signs (blood, mucus, foreign objects, straining / crying, outside the box), photos.
- Urine clumps: time, number, size (small / medium / large), abnormal signs (many very small clumps, frequent trips to the box, straining with no urine, blood, outside the box), photos.
- One cleaning can record both. When several cats share a box and it is unclear whose it is, record it as "shared".
- Poop and pee during outings are stored here too, marked "outing" (see F21). "Outside the box" does not apply to them.
- Ticking "straining with no urine" or "many very small clumps" shows an urgent alert at once (see "Standards and sources"), especially for male cats.

### F12 Vomiting and hairballs

- Record: time, which cat, type (hairball / undigested food / liquid or foam / other), abnormal signs (blood, low energy after, not eating after), photos.
- It is linked automatically with the meal within 3 hours before it (design parameter). That meal does not enter the preference estimate, and its details show "Vomited after this meal".
- Blood shows an urgent alert at once. For frequency alerts, see "Reminders and health alerts".
- Included in weekly and monthly reports and the vet PDF.

### F13 Water and water changes

In a home with several cats, water cannot be assigned to each cat, so this part is centred on water changes.

- Each change records which bowl, when and who. Each bowl has a change interval. The reminder comes when it is due and disappears after the change.
- Optional: amount poured and amount left. If entered, "(last poured − left now) ÷ days between" gives a daily household average, shown as a trend only and never per cat.
- Optionally, set a "control bowl" the cats cannot reach to measure evaporation, which is then subtracted.
- Assisted water is not recorded here and does not count towards the household average (see F20).
- When no amounts are entered, reports and the vet PDF only show how often water was changed, with no amount. Alerts about changes in drinking are only judged when there are amounts.

### F14 Daily memo

- One per cat per day: energy, appetite, litter box and play, each with three levels (good / OK / poor). The day's food, poop, urine clumps, vomiting and number of plays are filled in for reference, plus free text and photos.
- There is an evening reminder (21:30 by default, design parameter). The previous day's memo can still be added the next morning.

### F15 Health plan

As a cat's carer, I want medicine and all regular care in one place, with reminders when due and a record when done.

| Type | Items | How it reminds |
| --- | --- | --- |
| By dose | Medicine, eye drops, deworming | At planned times, each one confirmed separately |
| By last completion | Teeth brushing, ear cleaning, baths, nail trimming and so on | The timer restarts when done and reminds again after the interval |
| By date | Vaccines, checkups | Before the date (7 days and 1 day by default, design parameter). After it is done, enter the next date |

- Items can be custom, and an item's reminder type can be changed, such as reminding by date for monthly deworming.
- You set the intervals for vaccines, deworming and care following your vet's advice. The app gives no defaults.
- Each completion records: time, who did it, note, photos, and optionally cost and clinic. It can also be recorded directly without a plan.
- Vaccines and checkups can be linked to a vet visit (F16). When linked, the cost is counted once, under the visit.

Medicine, eye drops and deworming also have:

- Medicine is a kind of stock: generic name, strength, form, shelf life after opening. Each "given" deducts the planned dose. When less than 7 days are left, the app reminds you to get more (design parameter).
- Medicine plan: dose, time rules, start and end dates, grace time, who is reminded. Each dose is unique on the server. A second person tapping "given" gets 409 and sees who gave it and when. After the grace time it becomes "missed" and can be recorded late. Giving a double dose to catch up is not advised.
- Expired medicine is marked in red. Using an expired batch needs a second confirmation and is marked in exports. The app does not calculate or recommend doses.

### F16 Vet visits

- Each visit records: date, clinic, the problem, the diagnosis (as the vet said it), prescribed medicine, weight, follow-up date, cost, and photos of attachments (prescriptions, test results).
- Prescribed medicine can be turned into a health plan and medicine stock in one tap, with the dose from the prescription.
- If there is a follow-up date, the reminder comes 1 day before (design parameter).
- Visits appear under "Recent visits" in the vet PDF.

### F17 Litter

- Litter is a kind of stock. Each litter box records which litter it uses and how often it is fully changed (set by you).
- A full change is recorded once and deducts the amount used. A reminder comes when it is due.
- "Days left" for litter is calculated from the deductions, and litter goes into the shopping list like other stock.

### F18 Calculator

- By weight, age group, neutered or not and activity, it gives reference ranges for daily calories, grams of main food and water. For formulas and factors, see "Standards and sources".
- For kittens, pregnant or nursing cats, and cats with a recorded chronic illness, no value is given, only "Please use the amount your vet gave".
- You can set the vet's target by hand. It then takes priority and the calculated value is only for comparison. Every calculated value has "For reference only, follow your vet's advice" next to it.

### F19 Monthly spending

- Purchase prices of stock batches, vet costs and costs entered in the health plan are summed by month, split into: main food, cans, toppers and treats, litter, toys, medicine, vet visits, care, other.
- Shown in the monthly report and by month on the Reports page. Items without a price are not counted, and the app says how many there are.

### F20 Assisted water and food

As someone caring for a sick cat, I want water and food given by syringe or similar to be recorded separately, for the vet to see and without mixing it with what the cat eats and drinks by itself.

- Record: time, which cat, water or food, amount (mL for water, g for food, calories optional), method (syringe / dropper / feeding tube / other), reason, who gave it, the cat's reaction (went well / resisted / vomited), note, photos.
- Assisted water does not count as a water change or towards the household average. Assisted food does not count towards the eaten share, preferences or "which meal goes best". If calories are entered, daily calories list "of which assisted" separately.
- Assisted food does not count as eating by itself. It does not delay the "24 hours without eating at all" alert or make it disappear.
- If stock is used, a batch can be chosen for deduction. Choosing "vomited" offers to record a vomiting entry next.
- The vet PDF lists the number of times and the total. The app gives no suggested amount and shows "Please use the amount your vet gave".

### F21 Outings

As someone taking a pet out, I want to record how long we were out and what happened.

- Record: which pets, type (walk / vet / other), start and end time, duration (automatic, editable), memo, optional distance, photos. Tap start when leaving and end when back, or add it afterwards.
- Distance is entered by hand. The MVP does not read location.
- Poop and pee can be recorded on the way. There is only one copy, stored in the litter box records and linked to this outing: it can be seen in both places, and a change in one shows in the other.
- When an outing is deleted, the app asks whether to delete or keep the records made on the way.
- Poop on the way counts for the "48 hours without poop" check. "Litter box not recorded" only looks at the boxes at home.
- When the type is vet, it can be linked to a vet visit.
- The data is designed so dogs can be walked later. In the MVP only cats can be chosen, dog profiles are not open, and cat standards are not applied to dogs.

## Preferences and suggestions

The algorithms, formulas and open parameters for all estimates and analyses are collected in [algorithms.md](algorithms.md).

What a cat likes to eat or play with has three layers. Your manual tag comes first. Without one, an automatic rating estimated from the amount eaten (or play engagement) is used. Above that, they are summarized into type preferences and one sentence of advice. The automatic rating is based on the absolute amount eaten compared with this cat's usual meal, corrected for whether the food was finished, split across the main food and toppers, with more weight on recent data.

### Meals: three analyses

They answer three questions:

1. Which cans, as the main food, the cat likes and dislikes.
2. Which ingredients in the cans it likes and dislikes.
3. Whether this meal went well.

Conditions: a meal may have several components, portions differ, and appetite differs between breakfast and dinner. Only what is recorded anyway is used: how much of each was served, how much was left, which meal, when, toppers, and the main ingredients of the can. There is no change to feeding, no testing and no questions to answer.

The three questions share one model, which splits how much was eaten at a meal into the effects of the main food, toppers, meal slot, time since the last meal and that day's appetite. If some is left, that is how much it wanted. If it is finished, that only counts as "at least". Meals not touched at all are counted separately as a refusal rate. All three analyses run automatically on the server and return results as soon as a pickup is saved, with no R, AI service or manual step. For the algorithm and simulation checks, see part C of [algorithms.md](algorithms.md).

**1. Which cans it likes**

- Each can gets a "wanted amount" (usual meal = 100), with the effects of what was served with it, portion size and meal slot removed, compared with the average of all cans this cat has eaten.
- Shown as: likes / probably likes / neutral / probably dislikes / dislikes / can't tell yet. A conclusion needs at least 3 meals.
- Opening it shows which meals, how much was served and eaten, and what else was served. Frequent refusals are stated: "3 of 8 meals untouched".
- Examples: "Fish can 118, likes it (9 meals)", "Beef can 82, dislikes it".

**2. Which ingredients it likes**

- When a can has several ingredients (such as rabbit and chicken), different cans are compared to separate them: if it likes the rabbit can, is neutral about the chicken can, and rabbit with chicken lies in between, then it is rabbit that it likes.
- Only the ingredients you chose are used, with no percentage or order. They count equally: two ingredients are 1:1.
- A conclusion needs the ingredient to appear in at least 2 cans and 6 meals in total, and cans without it to have been served (design parameter). It is shown with the same levels as cans.
- When two ingredients always appear together, write "cannot be told apart". When a specific ingredient is uncertain, name only the category, such as "Likes fish, can't tell which kind yet".
- If it likes several cans with the same ingredient, the credit goes to the ingredient. If it likes only one, the credit goes to that can.

**3. Whether this meal went well**

- Compared with the usual meal in the same slot, because appetite differs between breakfast and dinner. Example: if it usually eats 45 g at breakfast and 35 g at dinner, then 30 g is "ate poorly" at breakfast and "normal" at dinner.
- Shown as: ate well (over 20% more, or finished and no less than usual) / normal / finished, normal (less than usual was served, it might have eaten more) / ate poorly (over 20% less) / untouched (design parameter).
- Shown right after pickup, with the grams eaten and the share. One more sentence states a fact about the food: "It usually dislikes this one" or "It usually likes this one, so this is unusual". Causes are not guessed.
- Extra meals are not rated. Health alerts for continued decline have their own rules (see "Reminders and health alerts").

**Common rules**

- Recent records matter more: each one decays with a half-life of 90 days (design parameter). In addition, the last 14 days are compared with earlier records every week. "Likes it more / less recently" is shown only when the difference is over 2.5 standard errors and at least 20%, two weeks in a row (design parameter).
- A can with little data starts from the average of cans with the same ingredients and texture, stated as "estimated from fish cans". Having no data is never taken as dislike.
- Meals that do not enter 1 and 2: not fed, amount unknown (shared bowl, "fed as planned", leftover missing), extra meals, days with a health alert or "poor" energy in the memo, meals followed by vomiting, and meals during a transition.
- Coaxed meals only count what the cat ate by itself before anything was added. The effect of coaxing is calculated separately: which addition led to the most extra eating, and how often it worked.
- Things always served together are shown as "cannot be told apart". When leftovers can be weighed separately, the app shows directly which was finished and which was left.
- Suggestions do not add or subtract points for "can't tell yet". They sample from the estimate and its error.
- Manual tags can be set at any time. Eating fast or coming at once is not taken as liking it more (see "Method references").

The model's conclusions are written as one sentence in the food details and weekly report:

| Case | How it is judged | Shown |
| --- | --- | --- |
| Likes it for itself | Wanted amount clearly above the average of all products | Likes it |
| Only eats it with a topper | Low wanted amount, but a high prediction together with a certain topper | "So-so alone, eats well with goat milk" |
| Likes it with any topper | High predictions across different toppers | "Likes it with any topper" |
| Do not go well together | Interaction term clearly negative | "Eats less when served with freeze-dried food" |
| Bored of it | Recent estimate below earlier, meeting the three conditions above | "Eating less of it recently, give it a few days' rest" |

When the manual tag and the automatic rating disagree, both are shown and suggestions follow the manual tag. The app asks once "Recent data shows it eats this well. Update the tag?"

### Which meal goes best

Each meal you named (breakfast, lunch and so on) has its own statistics, on the cat page and in weekly and monthly reports.

- Shown: average grams and kcal eaten, average amount served, average eaten share, finish rate (over 95% eaten counts as finished, design parameter), change between the last 14 days and before, and number of valid meals. Both the amount and the share are shown, because a low share of a large serving does not mean eating less.
- Only non-extra meals with a known amount are counted. With fewer than 3 valid meals, write "Not enough records". Without calories, only grams are shown.
- Everything recorded by meal has this analysis, including feeders that serve by meal with a leftover entered (labelled "estimate"). Feeders with only a daily total do not.
- Two numbers are given: how much was actually eaten, and how the meal itself does with the food effect removed, meaning "if every meal had the same food, which one would be eaten more".
- The food effect can only be removed if the same kind of food has been served at different meals. If it cannot be separated, the second number is not shown and the fact is stated as it is, such as "Only cans have been served at lunch, so we can't tell whether lunch goes well or the cans taste better".

### Toys: the same approach

Each toy in a play is one observation (three toys make three). The four engagement levels become 0, 33, 67 and 100 in the same regression, with these factors: the toy, how many other toys were used in the same play, time since the last play with this toy, which play of the day it is, and time since the last meal. The toy effect is layered by type and motion (toy effect = type effect + its own deviation), which gives "which kind it likes to play with". With little data it also shows "can't tell yet", handled in the same way as food.

### Collecting data and starting automatically

- Predictions and analyses need data first and start automatically once there is enough. The last onboarding page says what is available at once and roughly how long the rest takes: days left for dry food and cans about 1 week (range about 3 weeks, single products and treats about 4 weeks), eating less about 10 days, taste analysis and personal suggestions about 2 weeks (40 valid meals), favourite ingredients about 5 weeks, per-meal analysis with the food effect removed about 1 month, less play 4–5 weeks, boredom about 6 weeks. Urgent alerts such as difficulty urinating, blood in vomit and 24 hours without eating are available at once.
- After the start condition is met, conclusions increase gradually. The app says how long it usually takes: about half the cans can be told apart after 1 month of continuous records, about 60% after 2 months and about 70% after 4 months (simulated, 3 meals a day, 10 cans), converted to each user's own pace. It only says "usually" and never promises a date.
- Before the start, the place where the feature will appear shows progress and expected days, such as "26 of 40 meals, about 5 more days at the current pace", and says that filling in leftovers makes it faster. When it starts, the Today page says so once.
- Before the start, suggestions only follow stock, portions and rotation, with the note "Still learning its tastes".

### Suggestions

At every feeding reminder, or when "What to play with today" is opened, 3 suggestions are ranked in the order below, each with one reason (such as "Frozen first", "Not eaten for 5 days", "Likes it", "Trying again, last time was 12/10").

1. Filter: in stock or in portions; allowed at this meal; no chilled portions past their limit; no toys put away or retired; the can product from the previous meal is not suggested for this one (whether or not from the same can, and this comes before "about to expire"); with a transition plan, give the day's share of old and new food; when a cat is under treatment and the vet has restricted its food, only suggest food marked "prescription".
2. Safety and stock first: without breaking the no-repeat rule, chilled portions about to expire → frozen portions (oldest first) → others. When a portion about to expire is kept out by the no-repeat rule, ask as in the "not-in-time reminder" of F4.
3. Score: score = sampled wanted amount × (1 − refusal rate) − cooldown. The cooldown fades with the time since it was last eaten (or played with), and by default is almost gone after 2 meals for food and 24 hours for toys (design parameter). The sampled wanted amount uses Thompson sampling: one draw from the distribution of each option's estimate, so options with little data or not tried for a long time have a chance to rank high.
4. Retrying disliked items: suggested only at a suitable time, and at most once every 5 meals (design parameter). Suitable means: the last 2 meals were both ≥ 80% eaten, no health alert that day, and the previous meal was not refused. A food retry suggests "a small amount, together with something it likes" by default, so the whole meal is not refused. A toy retry goes in the first play of the day, when energy is good. After 3 retries in a row are rejected, it is not suggested automatically for 30 days (design parameter).
5. Basis for rotation: playing with the same toy repeatedly soon leads to habituation, and changing toys restores interest. Cats also lose motivation to eat the same food repeatedly (sources in "Standards and sources"). So cooldown and rotation are the default, but only among things the cat has already eaten or played with. New food is added by you.

All suggestions are only advice. Choosing something else is not blocked and does not affect records.

## Reminders and health alerts

There is no Apple developer account for now, so the server cannot push to phones, and every reminder is a local notification scheduled by the phone itself. Records still sync as usual, and you can see everything your family records. Only "a family member just recorded it" may not arrive in time to stop a reminder already scheduled on your phone.

### If a family member records it, does my phone know

- **It syncs:** when the app is opened, comes to the foreground, is pulled to refresh, or when iOS allows a background refresh, it fetches the latest records and cancels local reminders that are no longer needed.
- **What it cannot do:** a local notification is scheduled on your phone in advance and shown by iOS at its time. The app has no chance to ask the server first. If you have not opened the app in the meantime and no background refresh has run (iOS decides when), you will still get a reminder for something your family has already recorded.
- **How this is softened:** catch-up reminders say "A family member may have recorded this already, tap to check". Tapping syncs first and then shows the result, and if there is a record, who made it and when. Urgent alerts triggered by time carry a similar note (see "Urgent alerts"). Protection against double doses is not affected: when "given" is tapped, the server rejects a duplicate.
- Once there is a developer account, the server will check the latest records before pushing, so records that have synced will not cause false reminders, and the "may have recorded this already" note can go. One exception remains: if a family member recorded it but their phone is still offline, the server does not know either.

### Everyday reminders

| Reminder | When | Basis for the default |
| --- | --- | --- |
| Feeding | As set for each meal: a fixed time, or hours after the previous meal was served. The next meal alone can be changed. The notification includes the first suggestion, portions to use first and the transition share | Set by you |
| Pick up the bowl | 1 hour after wet food is served. No reminder for dry food by default, but you can set one. Scheduled at once on the phone that recorded the meal, which is the most accurate | Purina, PetMD: wet food should not stay in the bowl more than about 1 hour |
| How much was eaten | 15 minutes after pickup time with no leftover entered. Also for "fed as planned" and shared-bowl meals | Design parameter |
| Was this meal recorded | 60 minutes after the planned time with no record. "Fed" or "Not fed" can be chosen on the notification | Design parameter |
| Weigh the free-feeding bowl | When the daily weighing time has passed without weighing | Design parameter |
| Chilled portion about to expire | Before the first meal of the 3rd day after opening. If the no-repeat rule means it cannot be used in time, the question comes earlier in the feeding reminder | Purina, PetMD: 3 days in the fridge after opening |
| Frozen portion kept long | At half its limit, a note to use it soon. Again before the last meal within 3 days (adjustable) | Design parameter |
| Treats and toppers near the limit | Calculated on saving: notice at 8% of target calories, warning at 10% | WSAVA, VCA: treats < 10% |
| Litter box not recorded | No poop or urine clumps recorded by 21:00 (those on outings do not count) | Design parameter |
| Daily memo | Not written by 21:30 | Design parameter |
| Change water | More days since the last change than set for this bowl | Set by you |
| Full litter change | More days since the last full change than you set | Set by you |
| Medicine, eye drops, deworming | By the health plan. Once more after 30 minutes if still pending | Set by you (from the vet's prescription) |
| Teeth, ears, baths and so on | Longer since last done than the interval you set | Set by you |
| Vaccines, checkups | 7 days and 1 day before the due date | You set the date. The days in advance are design parameters |
| Follow-up visit | 1 day before the follow-up date | Design parameter |
| Food transition | At the first meal of each day during the transition, with that day's share | See "Standards and sources" |
| Stock | Earliest run-out ≤ delivery days, or about to expire | You set the delivery days, 5 by default |
| Reinstall the app | On the 6th day after installing with Xcode, a reminder to install it again | Without a paid developer account, an installed app stops opening after 7 days |

### Urgent alerts: shown as soon as they are found

The check itself takes no time. The difference is only in when something is "found":

- **Found through input:** difficulty urinating, continued decline and so on. The alert appears on your phone the moment you save the record. Your family's phones find it at the next sync and show a local notification at once.
- **Found through time:** "24 hours without eating at all" and "48 hours without poop" only become true as time passes, and no input can trigger them. So with every new meal or poop record, each phone schedules a local notification at "last ate + 24 hours" and "last poop + 48 hours", and moves it when there is a new record. If it is not moved in time, it rings.
- **Wording for alerts found through time:** the phone may not have synced a family member's record yet, so it says "There is no record of Mikan eating in the last 24 hours on this phone. A family member may have recorded it, please tap to check. If it really has not eaten, contact a vet". "No poop" works the same way. Tapping syncs first, and if there is a record, it shows who made it and when, and removes the alert. Urgent alerts found through input do not carry this note.
- **When the cat was not fed:** recording "not fed" does not delay the 24-hour alert. If every meal in those 24 hours was marked "not fed", the text becomes "Mikan has had no feeding record for 24 hours". If the reason is fasting required by the vet, it adds "If this is fasting your vet asked for, follow your vet's instructions". Eating by itself after coaxing counts as eating. Assisted food does not.

| Alert | Trigger | Source |
| --- | --- | --- |
| Not eating at all | In the last 24 hours, every meal with a known amount had an eaten share close to 0, no treats were eaten (assisted food does not count as eating), and there was no meal with an unknown amount | Cornell: 24 hours without eating can seriously affect an adult cat's health; VCA, University of Illinois: several days without eating bring a risk of fatty liver |
| Difficulty urinating | "Straining with no urine" or "many very small clumps" recorded | Cornell, MSD Veterinary Manual: urethral obstruction is an emergency, with higher risk for male cats |
| No poop | More than 48 hours since the last poop record | VCA: contact a vet after 48–72 hours without a bowel movement; Vets Now: see a vet after 48 hours |
| Blood in vomit | "Blood" ticked in a vomiting record | Cornell, MSD: vomiting with blood needs a vet promptly |
| Frequent vomiting | Vomiting other than hairballs more than once in 7 days, or 3 or more times in 24 hours | Cornell: vomiting more than once a week should be examined; MSD: more than one or two times a day, or lasting over 1–2 days, needs a vet |

Urgent alerts go to the whole family and ignore Do Not Disturb. The text only states what was observed and "please contact a vet", with no diagnosis. "No poop" is only active when poop was recorded on each of the last 7 days and the cat has its own litter records, to avoid false alerts when someone simply forgot to record.

### Continued decline (design parameters)

No standard limits from two authoritative sources were found, so each cat is compared with its own baseline. The check runs when a related record is saved, and the text is "Keep an eye on this. If it continues, ask your vet":

- Any one of energy, appetite, litter box or play in the memo is "poor" 2 days in a row.
- Daily calories below 70% of its own 14-day average 2 days in a row. Only meals with a known amount count, and a day with more than half its meals unknown is not judged.
- Fecal score ≥ 5 (soft) or = 1 (hard) twice in a row.
- Number of urine clumps differs from its own 7-day average by more than 50% 2 days in a row.
- Water (only when amounts are entered): the household's daily average differs from the 14-day average by more than 50%, with a note when the amount of wet food changed a lot.
- Average play engagement over the last 7 days below 70% of the 28 days before, and outside this cat's usual variation.
- 3 or more hairballs in 7 days (Cornell considers a hairball every week or two not unusual, and MSD says frequent hairballs need a vet, but neither gives a number).

When several items get worse together, they are combined into one alert. The same thing is not repeated within 24 hours.

### Do Not Disturb and sending rules

- Do Not Disturb is off by default. Feeding and medicine times you set and urgent alerts always ring on time. Turning it on only delays catch-up reminders (how much was eaten, was this meal recorded, litter box, memo, stock) and care such as teeth and baths until it ends. Its main use is to avoid being woken by catch-up reminders when feeding at intervals.
- Catch-up reminders ring on every family member's phone by default. Each kind can also be set to ring only for chosen members. Each phone only schedules the ones meant for it.
- The server has a "reminder plan" endpoint that returns the reminders due in the next 7 days and the cancel condition for each. The phone reschedules from it after every sync. iOS keeps at most 64 pending local notifications per app, so only the nearest 60 are scheduled.
- Actions directly on the notification: feeding → record a meal as suggested; pickup → enter the leftover; medicine → given; litter box → open the record page.
- Medicine doses are unique on the server and scheduled in the household's local time.
- If the user turns off notification permission or background refresh, a note stays at the top of the Today page.

## Standards and sources

Every standard value used in the app has at least two independent sources (industry guidelines, veterinary schools, veterinary manuals, peer-reviewed journals, or veterinary material from leading pet food companies). Values with only one source are marked in the table below and not used automatically. In the code, all standard values live in one file with a source link for each, and can be seen in the app by tapping "Source".

| Standard | Value | Source | Cross-check |
| --- | --- | --- | --- |
| Resting energy requirement (RER) | 70 × weight (kg)^0.75 kcal/day | AAHA 2021; Merck | Agree |
| Daily maintenance factor (neutered adult cat) | 1.2–1.4 × RER | AAHA: 1.2–1.4; Merck: 1.2 | Agree, range used |
| Factor (intact adult cat) | 1.4–1.6 × RER | AAHA: 1.4–1.6; Merck: 1.4 | Agree, range used |
| Factor (inactive / prone to obesity) | 1.0 × RER | AAHA; Merck | Agree |
| Factor (kitten) | 2.5 × RER | AAHA; Merck | Agree, but the MVP still asks for the vet's amount for kittens |
| Factor (weight loss) | 0.8 × RER of target weight | AAHA only | Single source, not used automatically. The amount for weight loss is set by the vet |
| Individual differences | May be 30% above or below the calculated value | Merck; AAHA (adjust by weight and body condition) | Same direction, the app only shows a range |
| Total water per day (cat) | About 50 mL/kg, or 80 × weight (kg)^0.75 mL | Royal Canin Academy; Merck | Two methods giving 200 and 226 mL for a 4 kg cat, used as a range |
| Complete food | A main food that keeps a pet healthy with only water added (総合栄養食 / complete and balanced) | ペットフード公正取引協議会 labelling rules, Article 3; 環境省 (Ministry of the Environment, Japan) pet food guidelines for owners | Agree. 一般食, 副食, 栄養補完食 and おやつ do not count |
| Treat limit | < 10% of daily calories | WSAVA; VCA (the other 90% from a complete and balanced main food) | Agree. The Ministry of the Environment's guide says within 20%, and the stricter 10% is used |
| Food transition | 7 days: 25% new food on days 1–2, 50% on days 3–4, 75% on days 5–6, 100% on day 7 | Royal Canin; PetMD (7–10 days, same shares) | Agree. AAHA mentions that some cats need longer, so it can be slowed down |
| Fridge limit after opening a can | 3 days | Purina; PetMD; FDA (refrigerate leftovers promptly, fridge ≤ 4°C) | Agree |
| Wet food in the bowl | Remove after about 1 hour | Purina; PetMD | Agree |
| Freezing cans | Affects taste and texture. Freezing the can itself is not advised | PetMD only | Single source, only used to mark thawed portions. The storage limit is 3 days by default (design parameter), adjustable |
| Not eating at all | Needs attention after 24 hours in adult cats | Cornell; VCA (fatty liver is common after 3–4 days without eating); University of Illinois | Same direction, the strictest 24 hours is used |
| Urethral obstruction | Straining with little or no urine is an emergency, with higher risk for male cats | Cornell (can be fatal within 24–48 hours of complete obstruction); MSD | Agree |
| Bowel movements | Most cats go about once a day. Contact a vet after 48 hours without one | VCA (48–72 hours); Vets Now (48 hours) | Agree, 48 hours used |
| Vomiting | Blood needs a vet promptly. More than once a week, several times a day, or lasting over 1–2 days also needs a vet | Cornell; MSD | Agree on blood. For frequency each gives its own limit in the same direction, and both are used |
| Fecal score | Purina 1–7, with 2 ideal | Purina veterinary chart; Royal Canin cat fecal chart (a separate 1–5 scale) | Both industry scales point the same way. Purina is used because it publishes an ideal score |
| Toy rotation | Playing with the same toy repeatedly leads to habituation, and rotation restores interest | AAFP/ISFM 2013 guidelines; Hall et al. 2002 | Agree |
| Small frequent meals, foraging | Small frequent meals and puzzle feeding are encouraged | AAFP 2018 feeding consensus; AAFP/ISFM 2013 guidelines | Agree, used as default advice for the feeding plan |
| Food novelty | Motivation to eat falls with the same food, and novelty changes preference | Bradshaw et al. 1996; Takahashi et al. 2026 (abstract checked: intake falls when the same food is given repeatedly and recovers after a change; the interval in the experiment was 10 minutes) | Same direction, used as the basis for cooling down food too |

### Calculating calories and water

```latex
\mathrm{RER} = 70 \times W_{\mathrm{kg}}^{0.75}, \qquad \mathrm{MER} = \mathrm{RER} \times k, \qquad \mathrm{grams} = \frac{\mathrm{MER}}{\mathrm{kcal\ per\ 100\,g}} \times 100
```

Example: a 4 kg neutered adult cat has an RER of ≈ 198 kcal and needs 238–277 kcal a day, which is 63–73 g of dry food at 380 kcal/100 g. Total water is 200–226 mL (including water in food; for wet food, subtract by the moisture on the package). The app only shows a range, with "For reference only, follow your vet's advice" next to it. Nothing is calculated without a weight from the last 30 days. If the main food has no calorie value, only kcal are shown.

### Method references (not standards)

The censored regression in the preference model comes from Tobin 1958. Thompson sampling for suggestions follows Russo et al. 2018. Using the absolute amount follows the one-bowl test in Aldrich & Koppel 2015. Not using eating speed follows Becques et al. 2014 (17 cats). The cooldown time, share of exploration, time decay and limits for "can't tell yet" in suggestions are design parameters, to be adjusted with real data after the trial.

### Sources

- AAHA 2021 Nutrition and Weight Management Guidelines, Box 1
- Merck Veterinary Manual: Nutritional Requirements of Small Animals
- Merck Veterinary Manual: Maintenance Fluid Plan in Animals
- Royal Canin Academy: The water requirements and drinking habits of cats
- ペットフード公正取引協議会：ペットフードの表示に関する公正競争規約・施行規則（第 3 条 目的の定義）
- 環境省：飼い主のためのペットフード・ガイドライン
- WSAVA: Guide to treats for cats
- VCA: Will my cat’s diet be balanced with treats?
- Royal Canin: How to transition your cat to a new diet
- PetMD: How to switch cat food
- AAHA: Tips and timelines (nutrition material for owners)
- Purina: How to store cat food
- PetMD: How to store cat food
- FDA: Proper storage of pet food and treats
- Cornell Feline Health Center: Anorexia
- VCA: Fatty liver syndrome in cats
- University of Illinois: Hepatic lipidosis when cats don’t eat
- Cornell Feline Health Center: Feline lower urinary tract disease
- MSD Veterinary Manual: Urinary emergencies in cats
- VCA: Constipation in cats
- Vets Now: Constipation in cats
- Cornell Feline Health Center: Vomiting
- MSD Veterinary Manual: Vomiting in cats
- Purina fecal scoring chart
- Royal Canin cat fecal scoring chart
- Ellis et al., AAFP and ISFM Feline Environmental Needs Guidelines, JFMS 2013;15:219–230
- Hall, Bradshaw & Robinson, Object play in adult domestic cats, Applied Animal Behaviour Science 2002;79:263–271
- AAFP 2018: How to Feed a Cat consensus statement
- Bradshaw et al., Food selection by the domestic cat, Comp Biochem Physiol A 1996;114:205–209
- Takahashi et al., Olfactory habituation and dishabituation dynamically regulate feeding motivation in domestic cats, Physiology & Behavior 2026 (doi:10.1016/j.physbeh.2026.115328)
- Tobin, Estimation of Relationships for Limited Dependent Variables, Econometrica 1958 (doi:10.2307/1907382)
- Cragg, Some Statistical Models for Limited Dependent Variables with Application to the Demand for Durable Goods, Econometrica 1971 (doi:10.2307/1909582)
- Russo et al., A Tutorial on Thompson Sampling, Foundations and Trends in Machine Learning 2018 (doi:10.1561/2200000070)
- Aldrich & Koppel, Pet Food Palatability Evaluation, Animals 2015 (PMC4494336)
- Apple Developer: Choosing a membership (apps installed with a free account stop working after 7 days)

## Data model

Business tables carry space\_id and are isolated automatically the way stock\_manager's space\_scope does it. Tables with deletable records use Trashable. Times are stored in UTC. The accounts table stays in stock\_manager, and the new database only stores account\_id.

| Table | Key fields | Notes |
| --- | --- | --- |
| spaces | kind (personal / shared), name, created\_by\_account\_id, remover\_account\_id, source\_space\_id (nullable, unique) | Personal spaces and households. source\_space\_id only notes which stock\_manager household it was imported from, to avoid opening it twice. Nothing is synced |
| members | space\_id, account\_id, name, color, position, joined\_at, archived\_at | Members, same structure as stock\_manager, without a PIN |
| space\_invites | space\_id, code\_hash (nullable), account\_id (nullable), name / color (nullable), invited\_by, status (pending / accepted / declined / cancelled), expires\_at (nullable) | Two kinds: an 8-character code (valid 7 days, used once), or sent directly to an account (with the name and colour that person has in the stock\_manager household; valid until answered, withdrawn, or the person joins another way) |
| shopping\_items | product\_id (nullable), name, quantity, unit, source (manual / forecast / retired\_toy), checked\_at, done\_at, member\_id | Shopping list, modelled on stock\_manager's restock |
| household\_settings | timezone, day\_start\_hour (default 4), toppers\_count\_as\_treats (default on), use\_bowl\_tare (default off), design parameters | Day boundary and household settings |
| pets | name, species (default cat), breed, sex, birth\_date, birth\_date\_estimated, neutered, clinic\_name, allergies, conditions, archived\_at | Several cats |
| pet\_weights | pet\_id, measured\_at, weight\_g, method (direct / hold) | Weight. The person's weight is not stored |
| feeding\_targets | pet\_id, source (calculated / vet), kcal\_per\_day, water\_ml\_per\_day | The vet's value overrides the calculated one |
| products | kind (dry / wet / topper / treat / litter / toy / med / other), brand, name, flavor, main\_ingredients (list, unordered), texture, completeness (complete / other), net\_weight\_per\_unit\_g, kcal\_per\_100g, moisture\_pct, prescription, toy\_type, toy\_motion, needs\_human, med\_generic\_name, med\_strength, med\_form, lead\_time\_days (delivery days), target\_cover\_days (days to keep in stock) | "The same product". Preferences and stock forecasts attach here |
| meal\_slots | name, sort\_order, mode (fixed / interval), fixed\_time, interval\_hours, after\_slot\_id, needs\_pickup, pickup\_minutes, default\_kind, active\_from, active\_to | The meals you named. Changes take effect from active\_from |
| meal\_slot\_overrides | slot\_id, date, due\_at, member\_id | "Next meal in N hours", once only |
| slot\_tags | product\_id or product\_kind, slot\_id | Allowed meals. product\_id wins |
| items | product\_id, quantity\_value, quantity\_unit, price, currency, purchase\_date, purchase\_channel, unopened\_expiration\_date, opened\_date, opened\_shelf\_life\_days, current\_expiration\_date, location, toy\_state (in\_use / stored / retired), retired\_at, retire\_reason | Stock batches, from stock\_manager |
| can\_openings | item\_id, opened\_at, served\_g, fridge\_g, discarded\_g, member\_id | How one opened can was split |
| portions | opening\_id, item\_id, location (fridge / freezer), weight\_g, stored\_at, expires\_at, thawed\_at, status (available / used / discarded) | One chilled or frozen portion |
| meals | slot\_id, placed\_at, picked\_up\_at, food\_bowl\_id, feeder\_id, given\_estimated, leftover\_g, leftover\_gross\_g (nullable), intake\_known, unknown\_reason (shared / plan\_only / leftover\_missing), is\_extra, shared, transition\_id, manual\_tag, note, member\_id | A meal |
| meal\_pets | meal\_id, pet\_id, slot\_id, local\_date, is\_extra, dedupe\_key (nullable, unique) | Protection against feeding twice. local\_date is calculated from the boundary on write. dedupe\_key is made of pet, slot and local\_date, and is empty for extra meals, deleted meals and meals without a slot. SQLite and MySQL both allow several nulls |
| meal\_skips | pet\_id, slot\_id, local\_date, reason (forgot / away / leftover / vet\_fasting / other), note, member\_id; unique per cat, slot and day | This meal was not fed. Void if fed later |
| meal\_components | meal\_id, role (main / topper / entice), added\_at, before\_level (none / little / half / most, nullable), before\_leftover\_g (nullable), item\_id, portion\_id, food\_text, given\_value, given\_unit, given\_g, kcal, leftover\_g (nullable), manual\_tag | Each thing in a meal. entice was added later to coax, and before is the state before adding it |
| food\_bowls | name, tare\_g | Empty bowl weight, used when "Weigh with the bowl" is on |
| feeders | name, product\_id, portion\_g, portion\_source (manual / calibrated), slot\_portions | Automatic feeders. Grams per portion are a fixed estimate |
| free\_bowls / free\_bowl\_events | bowl: name, pet\_ids, product\_id, food\_bowl\_id; event: bowl\_id, kind (refill / weigh), grams, gross\_g (nullable), at, member\_id | Free-feeding bowls |
| diet\_transitions | pet\_id, from\_product\_id, to\_product\_id, start\_date, days, extra\_days, status | Transition plans |
| treats | pet\_id, item\_id, quantity, unit, given\_g, kcal, given\_at, member\_id | Treats |
| play\_sessions | pet\_id, started\_at, duration\_min, note, member\_id | One play |
| play\_session\_toys | session\_id, item\_id, engagement (0–3) | Engagement for each toy |
| eliminations | pet\_id (null = shared), outing\_id (nullable), kind (poop / pee), occurred\_at, count, fecal\_score, clump\_size, flags, member\_id | Poop and urine clumps |
| vomits | pet\_id, occurred\_at, kind (hairball / food / liquid / other), flags, related\_meal\_id, member\_id | Vomiting and hairballs |
| bowls / water\_changes | bowl: name, is\_control, change\_every\_days; change: bowl\_id, changed\_at, added\_ml (nullable), remaining\_ml (nullable), member\_id | Water changes. Amounts are optional |
| litter\_boxes / litter\_changes | box: name, product\_id, full\_change\_days; change: box\_id, changed\_at, used\_g, member\_id | Full litter changes |
| assisted\_intakes | pet\_id, kind (water / food), amount\_ml, amount\_g, kcal, method, reason, reaction, item\_id (nullable), given\_at, note, member\_id | Assisted water and food |
| outings / outing\_pets | outing: kind (walk / vet / other), started\_at, ended\_at, duration\_min, distance\_m (nullable), memo, visit\_id (nullable), member\_id; pets: outing\_id, pet\_id | Outings |
| daily\_memos | pet\_id, date (unique), energy, appetite, elimination, play (good / ok / bad), text, member\_id | Daily memo |
| preference\_tags | pet\_id, product\_id, rating (love / ok / refuse), note, rated\_at, member\_id | Manual tags, with history |
| preference\_estimates | pet\_id, subject\_type (food / topper / combo / ingredient / texture / toy / toy\_type), subject\_id, estimate, std\_error, n, level (like / maybe\_like / neutral / maybe\_dislike / dislike / undetermined / inseparable), borrowed\_from, recent\_shift, algo\_version, computed\_at | Results for cans, ingredients, toppers and toys |
| meal\_assessments | pet\_id, meal\_id, expected\_kcal (grams when there are no calories), score, verdict (good / normal / finished\_normal / poor / untouched), food\_note, preliminary, algo\_version, computed\_at | Whether this meal went well, stored at pickup |
| recommendation\_log | pet\_id, context (meal / play), shown, reasons, chosen\_id, is\_retry, at | For cooldown, counting retries and later evaluation |
| vet\_visits | pet\_id, visited\_at, clinic, reason, diagnosis\_text, weight\_g, follow\_up\_date, cost, member\_id | Vet visits |
| health\_plans | pet\_id, category (med / eye\_drop / deworm / vaccine / checkup / teeth / ear / bath / custom), name, mode (dose / interval / date), item\_id (nullable), dose, time\_rule, interval\_days, next\_due\_date, remind\_days\_before, grace\_minutes, starts\_on, ends\_on, visit\_id | Health plan, extended from the medicine plan |
| health\_tasks | plan\_id, scheduled\_for, status (pending / done / skipped / missed), done\_at, item\_id, cost, clinic, visit\_id, note, member\_id; UNIQUE(plan\_id, scheduled\_for) | Each dose or care task, protected against duplicates |
| health\_records | pet\_id, category, name, item\_id, dose, done\_at, cost, clinic, visit\_id, note, member\_id | Records without a plan and extra medicine |
| photos | owner\_type, owner\_id, blob\_key, width, height, taken\_at, starred\_at (nullable), starred\_by | Photos and stars shared by all records |
| device\_tokens | account\_id, apns\_token, app\_version (used once there is a developer account) | Push |
| reminders | kind, pet\_id, target\_ref, due\_at, status (pending / sent / cancelled), dedupe\_key | Reminder plan and cancel conditions, used by phones to schedule local notifications |
| alerts | pet\_id, kind, triggered\_at, details, acknowledged\_by | Health alert records |
| notification\_settings | quiet\_start, quiet\_end, per\_kind\_recipients, urgent\_bypass\_quiet, memo\_time, litter\_check\_time | Reminder settings |
| reports | pet\_id, kind (weekly / monthly / vet / csv), range\_from, range\_to, generated\_at, stale, revision, changes (time, reason, old and new values of each update), photo\_ids, locale, file\_key, expires\_at | Reports and exports |
| activity\_log / write\_receipts | Same as stock\_manager | Activity feed and idempotent retries |

## Main API

The style follows stock\_manager: FastAPI, `/api/...` prefix, every write accepts an Idempotency-Key, and quantity changes carry expected\_quantity. Sign-in tokens are issued by stock\_manager and checked by this service (see "Repository, accounts and work split"). Except for paths starting with /api/spaces and /api/invitations, requests carry X-Space-Id to name the current space. Non-members get 404.

DELETE in the table below moves records to "Recently deleted", where they can be restored. Stock that was deducted is added back.

| Method | Path | Purpose |
| --- | --- | --- |
| GET / POST / PATCH | /api/spaces, /api/spaces/{id} | My personal space and households; create, rename |
| GET | /api/spaces/import-candidates | My households in stock\_manager, each marked: can be opened / already joined / invited / opened by whom |
| POST | /api/spaces/import | Takes the ticked household ids and opens them one by one; returns each result, never creating one that is already open |
| GET | /api/spaces/{id}/invite-candidates | For an imported household, the stock\_manager members not yet in the pet app |
| GET / POST / DELETE | /api/spaces/{id}/invites, /api/spaces/{id}/invites/{invite\_id} | Sent invitations; create a code or send to ticked members; withdraw |
| POST | /api/spaces/join | Join with a code |
| POST | /api/spaces/{id}/leave | Leave; the household is deleted when the last person leaves, after a second confirmation |
| DELETE | /api/spaces/{id}/members/{member\_id} | Remove a member, only by the creator (or whoever took over); needs a confirmation signed by stock\_manager |
| GET / POST | /api/invitations, /api/invitations/{id}/accept, /decline | Invitations I received; join or decline |
| GET / PATCH | /api/members, /api/members/{id} | Members of the current space; change my own name and colour |
| GET | /api/activity | Activity feed, paged |
| GET / POST | /api/trash, /api/trash/{kind}/{id}/restore | Recently deleted; restore |
| GET / POST / PATCH / DELETE | /api/shopping, /api/shopping/{id} | Shopping list; ticking also uses PATCH |
| POST | /api/shopping/{id}/done | Bought, turned into a stock batch |
| GET / PATCH | /api/household-settings | Time zone, day boundary, design parameters |
| POST | /api/onboarding | Submits cats, feeding plan, usual food and reminder settings at once; defaults for skipped items |
| GET / POST / PATCH | /api/pets, /api/pets/{id} | Cat profiles; PATCH archived=true to archive |
| GET / POST / PATCH / DELETE | /api/pets/{id}/weights | Weight, with weighing while holding the cat (only the difference is stored) |
| GET / POST / PATCH / DELETE | /api/products | Products (food, cans, toppers, treats, toys, medicine, litter) with main ingredients, complete food label and allowed meals |
| GET / POST / PATCH / DELETE | /api/items | Stock batches with price; returns expiry state |
| GET | /api/stock-forecast | For each product and kind: about / earliest / latest days left, when to buy, how much, how many meals were not recorded; with too few records, days collected and about how many to go |
| POST | /api/items/{id}/adjust | Stock count: counts as use, or thrown away or given away; carries expected\_quantity, a conflict returns 409 |
| POST | /api/items/{id}/open | Open a can: this meal, fridge, frozen portions and thrown away, submitted together |
| GET / PATCH | /api/portions | Chilled and frozen portions; PATCH to thaw or throw away; returns how long it has been stored and whether it can be used in time |
| GET / PUT | /api/meal-slots | Name, fixed time or interval, and pickup settings of each meal |
| POST / DELETE | /api/meal-slots/{id}/override | "Next meal in N hours", once only |
| GET | /api/recommendations/meal?pet\_id=&slot\_id= | 3 suggestions for this meal with reasons, portions to use first and the transition share |
| GET / POST | /api/meals, /api/meals/{id} | A meal (several cats, several components); POST deducts stock; returns 409 with who fed it and when if this cat already has this meal; is\_extra=true records an extra meal |
| POST / DELETE | /api/meal-skips | Record "not fed" with a reason; undo |
| POST / PATCH / DELETE | /api/meals/{id}/entices, /api/meals/{id}/entices/{entice\_id} | Coaxing: what was added, how much, how much was eaten before; deducts stock |
| PATCH | /api/meals/{id} | Pick up, fill in the leftover, tag; filling in does not deduct stock again. After the leftover is entered, returns whether this meal went well |
| DELETE | /api/meals/{id} | Undo, stock is added back |
| GET / POST / PATCH / DELETE | /api/free-bowls, /api/free-bowls/{id}/events | Free-feeding bowls, refills and weighing; GET returns the calculated amount eaten |
| GET / POST / PATCH / DELETE | /api/food-bowls, /api/feeders | Empty bowl weights; automatic feeders and grams per portion |
| GET | /api/pets/{id}/meal-slot-stats | Which meal goes best: actual amount, eaten share, finish rate, change, and the result with the food effect removed (with the reason when it cannot be separated) |
| GET / POST / PATCH / DELETE | /api/assisted-intakes | Assisted water and food |
| GET / POST / PATCH / DELETE | /api/outings | Outings; poop and pee on the way can be submitted together |
| GET | /api/toys/stats | Toy use, filtered by brand, type and shop |
| GET / POST / PATCH / DELETE | /api/diet-transitions | Transition plans; PATCH to slow down or end |
| GET / POST / PATCH / DELETE | /api/treats | Treats; returns the day's share of treats and toppers |
| GET | /api/recommendations/play?pet\_id= | What to play with today, with reasons |
| GET / POST / PATCH / DELETE | /api/play-sessions | Play records, several toys at once with their own engagement |
| GET / POST / PATCH / DELETE | /api/eliminations | Poop and urine clumps; with abnormal signs, also returns whether an urgent alert is triggered |
| GET / POST / PATCH / DELETE | /api/vomits | Vomiting and hairballs; also returns whether an alert is triggered and the linked meal |
| GET / POST / PATCH / DELETE | /api/bowls, /api/water-changes | Water changes; when amounts are entered, GET returns the household's daily average |
| GET / POST / PATCH / DELETE | /api/litter-boxes, /api/litter-changes | Full litter changes |
| GET / PUT | /api/pets/{id}/memos/{date} | Daily memo, with the day's summary filled in |
| GET / PUT | /api/pets/{id}/preferences | Manual tags and model estimates (including "can't tell yet") |
| GET | /api/pets/{id}/food-analysis | The three analyses together: cans, ingredients, whether recent meals went well; returns progress when there is not enough data |
| GET | /api/pets/{id}/preference-insights | Conclusions such as "only eats it with a topper", "do not go well together", "bored of it", "likes fish", "which kind it likes to play with" |
| GET / PUT | /api/pets/{id}/feeding-target, /api/pets/{id}/nutrition-estimate | Target amount and calculator |
| GET / POST / PATCH / DELETE | /api/vet-visits | Vet visits; can create a health plan at once |
| GET / POST / PATCH / DELETE | /api/health-plans, /api/health-tasks/{id}/done, /skip, /undo, /api/health-records | Health plan: medicine, deworming, vaccines, checkups and care; completing twice returns 409 |
| POST / DELETE | /api/devices | Register and remove APNs tokens (used once there is a developer account) |
| GET / PUT | /api/notification-settings | Do Not Disturb, who gets each kind of reminder, memo and litter check times |
| GET / PATCH | /api/alerts | List of health alerts, mark as seen |
| GET | /api/reports?kind=weekly or monthly | Automatic weekly and monthly reports |
| GET | /api/spending?month= | Monthly spending by category |
| POST | /api/pets/{id}/vet-reports | Vet PDF |
| POST | /api/exports/csv | Export raw data (one CSV per kind of record, packed as a zip) |
| GET | /api/reports/{id}/file | Download the PDF or zip, 404 after it expires |
| GET / POST / DELETE | /api/photos, /api/photos/{id}, /api/photos/{id}/image | Upload a photo and get a photo\_id to attach to any record; fetch the image; delete |
| PUT / DELETE | /api/photos/{id}/star | Star and unstar |

There is also GET /api/reminder-plan: it returns the current member's reminders for the next 7 days (feeding, pickup, catch-up, weighing free-feeding bowls, health plan, follow-up visits, water changes, full litter changes, transition, chilled and frozen portions, the times for "24 hours without eating" and "48 hours without poop", reinstalling the app) with the cancel condition for each, and the phone reschedules its local notifications from it after every sync. Background jobs run by each household's time zone and day boundary: at the boundary, the preference model is recalculated first, and if a week (Sunday) or month has just ended, the report is made next, so it covers the whole period and uses the latest model results.

## Screens and flows

Five tabs at the bottom: Today, Cats, Stock, Reports, Settings. A large "+" button in the middle opens the record menu. The most common actions, "record a meal", "pick up" and "clean the litter box", take no more than three steps and can be opened directly from a notification.

| Screen | Content | Main actions |
| --- | --- | --- |
| Onboarding | See F0 and F1: choose households → invite members → cats → feeding → usual food → who gets reminders → memo and litter check times → allow notifications | Every step can be skipped |
| Today | Health alerts and a "next up" card at the top (such as "Lunch 12:00, suggesting the frozen chicken can, frozen for 2 days"); below it each cat's timeline for the day: meals, treats, play, poop, urine clumps, vomiting, outings, assisted water and food, health plan, whether the memo is written | Tap a card to record; "Next meal in N hours"; tap an item in the timeline to edit |
| Record menu (+) | Meal, extra meal, open a can, free-feeding bowl, treat, play, litter box, vomiting, water change, litter change, weight, memo, health plan, assisted water and food, outing, vet visit | Photos can be added to every one |
| Meal | Choose cats (one or more) → suggestions (with reasons and transition share) or choose yourself → add toppers → amount of each (last amount by default) → photo → serve | The pickup countdown starts on save. If already fed, choose "Cancel" or "Record as extra meal" |
| Coaxing | On the Today page, tap "Add something to coax" on the current meal → choose what was added (last one by default) → how much was eaten before | How much was eaten can be skipped. The pickup countdown does not change |
| Pickup | Shows what was served and how much → enter the leftover (whole or separate; the total with the bowl when "Weigh with the bowl" is on) → shows whether this meal went well with one sentence → optional photo of the leftovers | Opened in one tap from the pickup notification |
| Open a can | Choose a can → drag to split: this meal / fridge / frozen portions → save | A meal can be recorded right after opening |
| Play | 3 suggestions for today → choose one or more toys → time it or enter the duration → engagement for each toy | One sentence of advice on types afterwards |
| Litter box | Poop: pieces + fecal score pictures; urine clumps: number + size; abnormal signs | Ticking an urgent item shows the alert at once |
| Health plan | Items due and coming up by date; history of each item | Done, skip, record late, change the plan |
| Outing | Start / end, or add the times later → poop and pee on the way → distance, memo, photos | Records on the way sync to the litter box records |
| Daily memo | Four items with three levels + the day's automatic summary + text + photos | Opened from the memo notification |
| Cats | Profile, weight curve, preferences (food / toppers / ingredients / toys / type conclusions, with "can't tell yet" listed separately), which meal goes best, transition plan, health plan, vet visits, calculator, vet export | Change tags, set targets, export PDF |
| Stock | Categories: food / cans / toppers / treats / toys / medicine / litter / supplies; "Chilled and frozen portions" listed separately at the top (with days stored); entry to the shopping list | Add (with main ingredients, complete food, price), open, change quantity, set allowed meals; for toys, see use, filter by brand, retire |
| Reports | List of weekly and monthly reports ("updated" mark on changed ones), monthly spending, health alert history | Open, share, export CSV |
| Settings | Switch space, members and invitations, import households from stock\_manager, definition of each meal, when the day starts, automatic feeders, free-feeding bowls, bowl weights, water bowls, litter boxes, reminders and Do Not Disturb, design parameters, language, recently deleted | — |

First use goes through onboarding (F1): it starts after signing in with a stock\_manager account and ends on the Today page.

## Weekly, monthly and vet reports

The two kinds are separate. Weekly and monthly reports are made automatically for the family, with preferences and advice. The vet PDF is exported by hand for the vet and only lists facts.

|  | Weekly / monthly report | Vet PDF |
| --- | --- | --- |
| Who triggers it | The server, at the day boundary after a week or month ends (by default 4 a.m. on Monday and on the 1st); the phone shows a local notification at 10:00 that day (design parameter) | You export it on the cat page |
| Period | The week (Monday to Sunday) / month that just ended, starting and ending at the day boundary | Your choice, last 30 days by default |
| Form | A page in the app, can be saved as PDF | A4 PDF, up to 3 pages |
| Language | App language | App language by default, can be switched between Chinese / Japanese / English on the PDF preview page |
| Preferences and advice | Included | Not included |

If records from the period are added or changed after the report is made (a memo written the next morning, or offline records sent later), the report is marked as needing an update and is made again the next time it is opened. Updates must be visible and never silent:

- The report list shows "updated". Inside, a line stays at the top, such as "Updated 12/28 14:20: 2 meals and 1 memo added". Tapping it shows who added them.
- Changed numbers show the old value next to them, such as "218 kcal a day (was 210)". If the summary sentence or a conclusion changed, the old one is shown too.
- This note is kept and visible to the whole family, listing every update. A change that affects nothing in the content does not count as an update.
- Updates are calculated only from records before the end of the period, so later data never changes an old report. A saved PDF states when it was made and which version it is.

### Content of weekly and monthly reports

1. One-sentence summary, such as "Ate 6% more than last week, poop normal, played less".
2. Eating: daily calories and target range, trend of the eaten share, the 3 most and least liked (with topper conclusions), which meal goes best, meals not fed and why, number of meals needing coaxing compared with the previous period, the coaxing that worked best, favourite ingredients, food that can't be told apart yet, share of treats and toppers, grams thrown away after opening cans.
3. Play: number, total time, engagement trend, favourite type, toys to rotate in next week.
4. Litter box and vomiting: number of poops and score distribution, number of urine clumps against its own baseline, number of vomits and hairballs.
5. Water and weight: whether water was changed on time; with amounts, the household's daily average; change in weight.
6. Condition: distribution of the four memo items, health alerts and continued decline in this period, share of medicine given on time, health plan completion, assisted water and food, vet visits, number and length of outings.
7. Photos: up to 6 starred photos from the period, the most recent ones if there are more. If none are starred, up to 6 are chosen at random from the period and then fixed, so they do not change every time. Random choice leaves out photos of the litter box, vomiting, vet visits and the health plan. The section is hidden only when there are no usable photos.
8. What to buy next: from the stock forecast, what may run out before the end of the next period (by the earliest day) and suggested amounts.

The monthly report also has a comparison with the previous month, changes in preference (such as "chicken can went from likes to neutral") and monthly spending (F19). Parts without enough data say "Not enough records this period". Nothing is forced.

### Content of the vet PDF

1. Header: cat's name, breed, sex, age, neutered or not, allergies and chronic illnesses, report period, time made. The owner's phone number and address are not included by default.
2. Key points: change in weight, daily intake against target, frequency of poop and urine clumps, number of vomits, share of medicine given on time, health alerts in the period.
3. Eating: daily calorie bars (with a target line, and days with unknown amounts marked), names and calories of current main food and toppers, transitions, share of treats and toppers, days of clearly lower intake, meals not fed, number of meals needing coaxing.
4. Litter box and vomiting: poops per day and scores, number and size of urine clumps, time and type of vomiting, dates and details of all abnormal signs.
5. Water: shown only when amounts were entered, with the household's daily average and water in wet food, noting that it is not for a single cat. Assisted water and food are listed separately: date, number of times, daily total, method and reaction, whenever there are records.
6. Medicine and visits: dose, frequency, start and end, due / given / skipped / missed for each medicine, extra medicine and expired batches; date, clinic and diagnosis of recent visits; last and next dates of vaccines, deworming and checkups.
7. Notes: text from memos and notes on records, in time order. Photos you tick can be attached (such as abnormal poop or vomit).
8. Footer: "This document was generated from records the owner made in the app. The data has not been medically verified."

Technically both are made on the server from HTML templates (WeasyPrint suggested, with embedded Noto Sans CJK). PDF files are deleted from the server after 24 hours and can be made again.

Raw data can also be exported as CSV on the Reports page: choose a period, one file per kind of record (meals, treats, play, litter box, vomiting, water changes, assisted water and food, memo, weight, health plan, vet visits, outings, stock and spending), packed as a zip, in UTF-8 with BOM so Excel opens it correctly. Photos are not included, and it is also deleted after 24 hours.

## Repository, accounts and work split

### The new repository

The new repository (project name pet\_manager, already created) copies these tested modules from the latest main of stock\_manager on GitHub, and they develop separately afterwards: household spaces and members (space\_services, space\_scope, members), stock batches and units (items, quantity.py, check\_expected\_quantity), idempotent retries (idempotency.py), shopping list, activity feed and recently deleted, photo upload, three languages, deployment (Dockerfile, Caddyfile, alembic); and the iOS network layer and write queue (Networking, Store+Sync). The accounts module is not copied. stock\_manager's is used directly. Bugs fixed in both have to be changed twice, with issues linked to each other.

CI runs both SQLite and MySQL 8.4 tests like stock\_manager. It is deployed on our own server with a separate subdomain and database.

### How shared accounts work

- Sign-in, registration, password changes and email verification all use stock\_manager's existing /api/auth and /api/account. The new app's sign-in page calls them directly and gets a session token.
- When the pet backend receives a request, it checks the same token with stock\_manager's GET /api/account and caches the result by token hash for 60 seconds. The two services do not share a database.
- Households can be imported from stock\_manager but are stored as two copies that are not synced afterwards (see F0).
- After an account is deleted in stock\_manager, the next check by the pet backend fails and the user is signed out. Deleting an account is different from linking households: once the account is gone, that person's membership in the pet app is cleared too.
- GET /api/account cannot be used to clean up data of deleted accounts: a deleted account, an expired session and an invalid token all return the same 401 session\_invalid. stock\_manager needs an endpoint only for the pet backend (with its own service key, not public) that takes a batch of account\_id values and returns which still exist. It is called once a night. Data is cleaned up only when the endpoint clearly says the account does not exist. On a failed request, timeout or 401, nothing is deleted.
- stock\_manager needs three new endpoints, and one existing endpoint is used as it is:

| Method | Path (stock\_manager) | Purpose | Status |
| --- | --- | --- | --- |
| GET | /api/spaces | Households the user belongs to: id, kind, name, number of people. Uses the user's own token | Exists |
| GET | /api/spaces/{id}/members | Members of this household with an account: account\_id, name, colour. Uses the user's own token, returns 404 to non-members, never returns email addresses | **New**. The existing /api/members does not return account\_id, so invitations cannot be sent to the right person |
| POST | /api/account/confirmations | Checks the password before removing a member: the app sends the auth\_key derived from the password and the action (which member of which space to remove) and gets a signed confirmation, valid for 5 minutes and for this action only. The existing limit on password confirmations applies. The pet backend checks the signature, account and action with the service key | **New** |
| POST | /api/internal/accounts/exists | Takes a batch of account\_id values and returns those that still exist. Uses the service key, not public | **New** |

- v0.2: when both apps are under the same Apple developer team, a shared keychain can be used, so a phone signed in to stock\_manager does not need the password again in the new app.

### Work split

| Work | Backend | iOS |
| --- | --- | --- |
| API | OpenAPI first for each milestone, written after both sides confirm | Models and requests from the OpenAPI |
| Onboarding and settings | Onboarding endpoint, household settings (day boundary, design parameters), definition of each meal | Onboarding flow, settings pages |
| Records | Tables, API, stock deduction, splitting cans, calculations for free-feeding bowls and feeders, bowl weight, transition share, protection against feeding twice, health plan, outings, assisted water and food, photo storage | Today page, record menu, record pages (including vomiting, vet visits, litter changes, health plan, outings, assisted water and food), camera and background upload, offline queue |
| Reminders | Reminder plan endpoint, health alert rules, deduplication; APNs sending once there is a developer account | Scheduling local notifications from the plan, background refresh, notification actions, reminder settings |
| Preferences and suggestions | The three analyses (cans, ingredients, whether this meal went well), which meal goes best, automatic recalculation after pickup, suggestion endpoints and reason texts | Suggestion list, preference page, rating after pickup |
| Reports and export | Weekly and monthly data and PDFs, vet PDF, monthly spending, CSV export | Report pages, spending page, sharing |
| Standards | File of standard values (each with its source) | "Source" pop-up |

### Milestones

1. M0 Skeleton: new repository, copied modules, account checks, the three new stock\_manager endpoints (household members, password confirmation, whether an account exists), personal spaces and households, import and invitations, household settings, CI, subdomain deployment.
2. M1 Records: onboarding, cats, stock (ingredients, complete food, price), opening cans and portions, feeding plan, meals, extra meals, automatic feeders, free-feeding bowls, bowl weight, treats, transitions, play, retiring toys and toy use, litter box, vomiting, water changes, litter changes, assisted water and food, outings, memo, photos and stars, vet visits; the whole health plan (plans, records and reminders), so the reminder plan endpoint and the basics of local notifications are also built here.
3. M2 Other reminders: feeding (fixed, interval, one-time change), pickup, not recorded, portions kept long, follow-up visits, water and litter changes, reinstalling the app, urgent alerts, continued decline (local notifications).
4. M3 Preferences and suggestions: the three analyses (which cans it likes, which ingredients it likes, whether this meal went well), which meal goes best, cooldown, retries, type summary.
5. M4 Reports: weekly, monthly, vet PDF, monthly spending, CSV export.

After each milestone, install it on our own phones with Xcode and use it for a week before starting the next. Without a paid developer account, an app installed this way stops working after 7 days and has to be installed again from Xcode. TestFlight and server push both need a paid account. Data is on the server, so reinstalling loses nothing.

## Privacy and security

Records contain family members' names, daily routines, the usual clinic and many photos taken at home. The principle is to collect only what is needed, share nothing by default, and be able to delete everything.

- From stock\_manager, only the household name and the members' names, colours and account ids are read. Email addresses, stock and recipes are not.
- Data is isolated by space and fully shared within a family. The pet backend never handles passwords and only checks tokens issued by stock\_manager.
- Location data such as GPS is removed from photos before upload. They are stored on our own server and deleted with the record.
- No third-party analytics or advertising SDKs. The MVP sends no data to AI services.
- Lock screen notifications show only the cat's name and the task by default (such as "Mikan: time to pick up the bowl"). Whether medicine names are shown can be turned off in Settings.
- The vet PDF does not include the owner's phone number or address by default, and only the photos you ticked. PDFs are deleted from the server after 24 hours, and downloading requires signing in.
- The CSV export contains all records of the household (including who recorded them and how much was spent), and any member can export it. Downloading requires signing in, files are deleted after 24 hours, and photos are not included.
- When weighing while holding the cat, the person's weight is only used on the phone to calculate the difference. It is not uploaded or saved.
- When someone leaves a household or deletes their account and they are its only member, the records and photos are deleted with it.
- For the App Store, the privacy label states: email (account) and user content (cat records and photos) are collected, and are not used for tracking.

## Known limitations

- One server only: when stock\_manager is down, the pet app cannot check sign-ins or sync either. The offline queue covers short outages, and records are sent once back online.
- No paid developer account: after a family member records something, reminders already scheduled on your phone may not be cancelled in time. The app has to be reinstalled with Xcode every 7 days, with a reminder on day 6.
- Automatic feeders have some error at each serving, and the app can only use the fixed value you enter. Removing the error needs hardware that weighs the food.
- When several cats share food and water bowls, eating and drinking cannot be assigned to each cat. Those meals do not enter preferences or trigger "not eating at all", and water is only shown for the household.
- A few limits have only one source or are inferred (counting toppers towards the treat limit, number of hairballs, part of the vomiting limits). They are marked in "Standards and sources" and in the features, and can all be changed.

## Open questions

Product questions are settled under "Decisions made". Items marked [TBD] in [algorithms.md](algorithms.md) are adjustable defaults. The suggested values are used first and adjusted after the trial. Server push and TestFlight will be added once there is an Apple developer account.
