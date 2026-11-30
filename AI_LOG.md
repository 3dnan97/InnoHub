# AI Log

This log records which AI tools I used and where I had to correct them.

## Tools Used

- GitHub Copilot Chat (the chat UI displayed the model as GPT-6 Luna): used for planning, setup, implementation guidance, and troubleshooting.
- Claude Code (Anthropic, in VS Code): used from task 4 on to review and fix the classifier, rewrite the prompt for batch requests, build the report page, write the evaluation script for Bonus A and the watcher for Bonus B, and to draft the README. I reviewed, ran and tested every change.
- Google Gemini API (`gemini-3.5-flash-lite`): first a manual connectivity smoke test (`test_gemini.py`), then the classifier in the pipeline, using `prompts/classify.md`. It classified all 3,464 comments of delivery_1 and delivery_2.

## Corrections

1. **What was wrong:** Copilot recommended `gemini-3.8-flash` as the initial model without first checking its free-tier quota. It also suggested `gemini-2.5-pro`, which is not available on the free tier.
	
    **Correction:** I researched the free-tier quotas per model myself (requests per day) and chose `gemini-3.5-flash-lite`: it has the most daily requests and is good enough for this classification task.
	
    **How I noticed:** The request to `gemini-3.8-flash` returned HTTP 429 with a free-tier limit message. The smoke test with `gemini-3.5-flash-lite` then returned `Hello, World!`.
2. **What was wrong:** Copilot initially designed `openfda_reactions` with `product_id` as part of its key, even though openFDA counts are queried by ingredient.
	
    **Correction:** Changed the table key to `(ingredient_name, reaction_term)` and query each distinct ingredient once.
	
    **How I noticed:** I pointed out that products sharing an ingredient would otherwise store duplicate copies of identical ingredient-level counts.
3. **What was wrong:** Copilot initially treated every openFDA 404 as a valid no-match result, which could replace existing stored reactions when a query or endpoint error returned 404. It also did not warn clearly when a real no-match response produced zero terms.
	
    **Correction:** Preserve existing rows for unexpected 404s and request failures; replace rows only for an explicit openFDA `NOT_FOUND` / `No matches found` response. Successful no-match responses now log a warning saying 0 terms were stored.
	
    **How I noticed:** The API and database behavior were traced with live and mocked 404/400/timeout cases, and tests were added to verify that stored results survive request failures.

4. **What was wrong:** The first classifier sent one request per comment, which broke the free-tier limit of 15 requests per minute, and it had no retry: every failed request was saved as `llm_failed`. After I switched to batches, a second problem showed up: the prompt still told the model it gets "ONE comment" and must return "one JSON object", while the code sent 10–20 comments and expected a `results` array. The model sometimes followed the prompt, so whole batches were rejected.
	
    **Correction:**
    - Batching: several comments per request, with a pause between requests (5 s = 12 per minute) and a cap on requests per run (the daily limit is 500). Batch size 10 keeps accuracy close to one-by-one while ~3,000 comments fit in one day. With a paid LLM I would use smaller batches (even 1), since the limit would no longer be the problem.
    - Retry: a failed or incomplete answer is retried once (only the missing comments). On a per-minute 429 the pipeline waits 60 s; when the daily quota is used up it stops and leaves the rest for the next run.
    - Rewrote the output section of the prompt for batches, and let Gemini enforce a fixed JSON schema (`response_json_schema`). Valid answers in a batch are kept even if others in the same batch fail.
	
    **How I noticed:** I saw a lot of `llm_failed` rows after the first runs. The log showed the status code and message (`429 RESOURCE_EXHAUSTED`, "You exceeded your current quota"), and in Google AI Studio I checked my limits: 15 requests per minute and 500 per day. After batching, one run still had 323 of 500 comments `llm_failed`. Grouping the stored `raw_response` by error showed 233 quota errors (429), 80 "batch response must contain a results array" and 10 invalid JSON.

5. **What was wrong:** The keyword safety net for side effects (written with Claude) only listed symptom words. It missed real side effects that people describe without one: "weird metallic taste", "my mouth is like a desert", "rote Pünktchen um den Mund", "die Haut sieht dünner aus".
	
    **Correction:** Added those phrasings to the keyword list, with tests, and checked that they create no new false alarms.
	
    **How I noticed:** For Bonus A, `evaluate.py` also compares the LLM with the keyword net on every comment. With the first list, 27 comments the LLM had flagged matched no keyword, so they would have been missed if the LLM call had failed. After the fix it is 0.

6. **What was wrong:** Claude's first version of the watcher (Bonus B) identified a delivery only by its folder path. Renaming a folder made it look like a new delivery, so the pipeline ran again on data it had already processed. The watcher also gave little feedback in the terminal: no sign that it was still running, and no message for folders it skipped.
	
    **Correction:** My idea: identify a delivery by its content. The watcher now compares the fingerprint of the files (a hash of the CSVs) with the deliveries already processed, so a renamed or copied folder with identical files is skipped ("same files as delivery_2, already processed"). I also asked for clearer messages: a "still alive" line every few minutes, a clear line when a delivery fails (with the retry time), and a message when a folder is skipped, waiting or removed. Each message is shown once, not on every check.
	
    **How I noticed:** I tested the watcher by hand: I renamed `delivery_2` to `d` and moved it back into `data/`, and it ran the whole delivery again. Renaming it back to `delivery_2` made it run once more. The re-runs were harmless (nothing was duplicated, 0 LLM requests), but they were unnecessary and would have been expensive after a prompt change.
