# Notes for the README: data problems, what I did, and why

How I found them: I looked at every CSV with pandas before writing any cleaning code, and I checked
the results again in the database after loading. The numbers can be reproduced with the pipeline
log (`python main.py data/delivery_1`).

**Rules I followed**
1. Fix only what I am sure about. If a value looks wrong and I can't be sure what it should be,
   the pipeline writes a warning and stores NULL. It never guesses.
2. Never delete anything that could hide a side effect. A comment is only dropped if it is an
   exact copy of another one.
3. Cleaning is code (`pipeline/clean.py`), not manual work, so the same rules apply to every new delivery.

**Where to see what the pipeline did and what it wasn't sure about**
Every run prints its messages on screen and appends them, with a timestamp, to `logs/pipeline.log`. `INFO` lines say what was changed and how many rows were affected, `WARNING` lines say something unexpected was found, for example orphan comments or a value that could not be read. Each run starts and ends with a header line that names the delivery, so runs are easy to tell apart.

---

# Part A: Task 2, data problems in delivery_1

## Campaigns (10 rows)

| Problem | How many | What I did | Why |
|---|---|---|---|
| Campaign `C05` appears twice with identical values | 1 row | Dropped the copy | An exact copy adds no information, and the ID must be unique (primary key). |
| `C07` has product `P1`, but the product is `P01` | 1 row | Changed to `P01` | There is no product `P1`, and the pattern is clear. Without the fix, the link to `products` would break. |
| `C02` start date is `01.12.2025` while all others are `2025-12-01` | 1 row | Converted to `2025-12-01` | One date format everywhere. `01.12.2025` is day.month.year (German style). |
| `C04` budget is `25.000` | 1 row | Stored as `25000` | The dot is a thousands separator (German style). All other budgets are in the thousands, so 25 euros would make no sense. |

## Posts (73 rows)

| Problem | How many | What I did | Why |
|---|---|---|---|
| `PO0011` appears twice with identical values | 1 row | Dropped the copy | Same reason as above. |
| Platform written in many ways: `FB`, `IG`, `Insta`, `facebook`, `tiktok`, `youtube` | 10 rows | Mapped to four names: Facebook, Instagram, TikTok, YouTube | Otherwise the report would count "TikTok" and "tiktok" as different platforms. An unknown spelling is kept as it is and logged. |
| Impressions with a dot: `86.073` and `209.190` | 2 rows | Stored as 86073 and 209190 | Same thousands-separator pattern as the budget. The other posts have 5 to 6 digit numbers, so these are not decimals. |
| Impressions missing (`PO0023`, `PO0058`) | 2 rows | Stored as NULL | I don't know the real value and won't invent one. |

## Comments (3,105 rows)

| Problem | How many | What I did | Why |
|---|---|---|---|
| Exact duplicate rows | 75 | Dropped the copies | Same ID and same content, so nothing is lost. 3,030 comments remain. |
| **Five different timestamp formats**: `2026-05-25 20:33:00`, `2026-01-04T18:49:00Z`, `13.08.2026 17:52`, `12/31/2025 02:16 PM`, and Unix numbers like `1772068860` | 505 rows are not in the standard format | Converted all to `YYYY-MM-DD HH:MM:SS` | Mixed formats can't be sorted or compared. |
| **Orphan comments**: the post ID doesn't exist | 25 | Kept them. `post_id` is NULL, and the original ID stays in `post_id_raw` | See below. |
| Empty text or placeholder text (`NULL`, `n/a`, blank) | 42 | Stored as NULL, and will not be sent to the LLM | There is no text to analyse. They get "no content" in the output. |
| Spaces before or after the text | 75 | Trimmed | Spaces would make equal comments look different. |
| Broken characters, like `fÃ¼r` instead of `für` and `12,99â¬` instead of `12,99€` | 3 | Repaired the encoding, including emojis | The text was read with the wrong encoding. The repair only runs when it works cleanly. |
| HTML codes in the text: `&lt;3` means `<3`, `&amp;` means `&` | 65 | Converted to the real characters | The LLM and any text comparison should see real text. |
| Spam: giveaways, crypto, "cheap meds without prescription", easy-money links | about 190 (keyword count, not exact) | **Not removed** | See below. |

### Why orphan comments are kept
The 25 orphan IDs all look like `PO9xxx`, while the real posts are `PO0001` to `PO0072`. It is not a
typo or a formatting problem, so there is nothing to fix. Some of them mention possible side
effects, for example `CM000276`: "my mouth is like a desert every morning now" (dry mouth). A comment
that might describe a side effect needs a human to look at it, even if its post is missing. So I
keep them. In the report they are marked "post unknown". The original ID is kept in `post_id_raw`,
so nothing is lost, and if the post arrives later the comment is linked automatically.

### Why spam is not removed
A spam comment can also contain a side effect. Later in delivery_2, `CM002737` is spam ("Earn 500€
a day from home") and was edited to add "My skin got red and swollen after using it". If I had
filtered spam out, I would have lost it. The LLM labels spam as spam, and the side-effect rule is
checked separately.

## Products (3 rows)
No data problems. The `active_ingredient` column contains the strength and sometimes the salt
(`Diphenhydramine HCl 50 mg`, `Calcium Carbonate 680mg`, `hydrocortisone 1%`). openFDA needs just
the substance name, so I added a cleaned column `ingredient_name`: `diphenhydramine`,
`calcium carbonate`, `hydrocortisone`. The original value is kept.

## Things I checked that were fine
- Every `campaign_id` in posts exists in campaigns.
- No comment was written before its post was published.
- Likes never exceed impressions (the pipeline now warns if they do).
- All posts are inside the dates of their campaign.
- Every post has at least one comment.
- Posts use one timestamp format; `edited_at` is empty in every delivery_1 comment (expected).

## Decisions and assumptions (task 2)
- **Day or month first?** Slash dates are month/day (`12/31/2025`): the first number never goes above
  12 while the second goes up to 31. Dotted dates are day.month (`31.12.2025`): the reverse.
- **Timezone:** the sources don't say. I treat every timestamp as UTC and store it without a timezone.
  Unix numbers and dates ending in `Z` are UTC anyway.
- **Numbers:** impressions and likes are counts, so a dot or comma can only be a thousands separator.
  Anything else (`1.2K`, `2010.5`, `-5`) is not guessed: warning and NULL. The budget is money in
  euros: a dot before exactly three digits is a thousands separator, and a comma is a decimal
  separator (`12.500,50`).
- **Budget is a whole number** in all deliveries so far, so the column is `INTEGER`. If a budget with
  cents ever arrives, the pipeline logs a warning.
- **Combination products** (two ingredients in one product) are not handled yet.

---

# Part B: Task 6, delivery_2

Delivery_2 has campaigns, posts and comments, but no `products.csv`. It goes through the same
pipeline and the same cleaning rules as delivery_1. The loader doesn't need the products file,
because it looks up existing products in the database.

## What is new, what is repeated, what is edited

| What | Number | What I did |
|---|---|---|
| Comment rows in delivery_2 | 514, of which 10 are exact duplicates | Dropped the duplicates |
| Comments not seen before | 434 | Inserted |
| Comments already in delivery_1 | 69 | 39 are identical (left alone), 30 are changed (updated) |
| New posts | 14 (`PO0101` to `PO0114`) | Inserted |
| New campaign | `C10` (product `P03`, budget 20000) | Inserted |

## The 30 edited comments
They have a new text and a filled `edited_at`:
- 15 only add "(edited: typo)".
- **15 add a new sentence, and every one describes a possible side effect** that the original text
  didn't have: for example "Herzrasen" (racing heart), "Der Ausschlag wurde mit Dermolyx schlimmer"
  (the rash got worse), "tagelang Verstopfung" (constipation for days), "extrem trockenen Mund und mir
  war schwindelig" (dry mouth, dizzy), "My skin got red and swollen".

What I did:
- An edited comment replaces the old version in the database, so the data is up to date.
- It must be analysed again, because a comment that was fine after delivery_1 can be a side effect now.
  I don't skip the "typo" edits either, because it is only 15 extra checks and a wrong guess is
  the one thing I can't afford.
- The same ID can appear twice in one delivery (`CM000276`: unchanged and edited). I keep the one with the latest `edited_at`.
- Running an old delivery again after a newer one must not undo edits. An incoming comment that is
  older than the stored one is skipped (shown as `stale` in the log).

## Other data problems in delivery_2 (same kinds as delivery_1, same rules)

| Problem | How many |
|---|---|
| New platform spellings `YT`, `instagram`, `tiktok` | 3 posts |
| Impressions with a dot (`192.165`, `11.786`) | 2 posts |
| Impressions missing (`PO0111`) | 1 post |
| Orphan comments (`PO9xxx`) | 6 comments. Two were already orphans in delivery_1, so 4 are new. 29 orphans in total. None of the 25 older orphans got their post. |
| Empty or placeholder text | 6 |
| Spaces around the text | 10 |
| Broken encoding | 1 |
| HTML codes | 13 |
| Spam (keyword count, not exact) | about 30 |

Timestamps use the same formats as delivery_1, `edited_at` is always in the standard format, and no
comment was written before its post.

## Running the pipeline again
- Running the same delivery twice changes nothing (all rows show as `unchanged`).
- I tested the order delivery_1, delivery_2, delivery_1, delivery_2, delivery_2, delivery_1: the 30
  edits stay, and nothing is duplicated.
- The LLM is only called for new comments and for comments whose text changed. The second run of
  delivery_2 made 0 API requests (see the README, "New deliveries").
