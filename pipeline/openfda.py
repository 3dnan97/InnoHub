"""Fetch and store openFDA reaction counts by product ingredient."""
import logging
from datetime import datetime, timezone

import requests

logger = logging.getLogger(__name__)

API_URL = "https://api.fda.gov/drug/event.json"
INGREDIENT_FIELD = "patient.drug.openfda.substance_name"
REACTION_FIELD = "patient.reaction.reactionmeddrapt.exact"
DEFAULT_LIMIT = 10
REQUEST_TIMEOUT = 30


def fetch_reactions(ingredient, limit=DEFAULT_LIMIT):
	"""Return the most-counted reaction terms for one active ingredient."""
	if not ingredient or not ingredient.strip():
		return []
	if not 1 <= limit <= 1000:
		raise ValueError("limit must be between 1 and 1000")

	response = requests.get(
		API_URL,
		params={
			"search": f'{INGREDIENT_FIELD}:"{ingredient.strip()}"',
			"count": REACTION_FIELD,
			"limit": limit,
		},
		timeout=REQUEST_TIMEOUT,
	)
	if response.status_code == 404:
		try:
			error = response.json().get("error", {})
		except (ValueError, AttributeError):
			error = {}
		message = str(error.get("message", "")).casefold()
		if error.get("code") == "NOT_FOUND" and "no matches found" in message:
			return []
	response.raise_for_status()

	payload = response.json()
	if not isinstance(payload, dict) or "error" in payload:
		raise ValueError(f"Unexpected openFDA response for {ingredient!r}")

	reactions = []
	for item in payload.get("results", []):
		try:
			term = str(item["term"]).strip()
			count = int(item["count"])
		except (KeyError, TypeError, ValueError):
			continue
		if term and count >= 0:
			reactions.append({"reaction_term": term, "report_count": count})
	return reactions


def enrich_ingredients(conn, limit=DEFAULT_LIMIT):
	"""Refresh stored reaction counts once per distinct cleaned ingredient."""
	ingredients = conn.execute(
		"SELECT DISTINCT ingredient_name FROM products "
		"WHERE ingredient_name IS NOT NULL AND TRIM(ingredient_name) != '' "
		"ORDER BY ingredient_name"
	).fetchall()
	stored = 0

	for (ingredient,) in ingredients:
		try:
			reactions = fetch_reactions(ingredient, limit=limit)
		except (requests.RequestException, ValueError) as error:
			logger.warning(
				"openFDA query failed for %s: %s; existing results kept",
				ingredient,
				error,
			)
			continue

		fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
		conn.execute("DELETE FROM openfda_reactions WHERE ingredient_name = ?", (ingredient,))
		conn.executemany(
			"INSERT INTO openfda_reactions "
			"(ingredient_name, reaction_term, report_count, fetched_at) "
			"VALUES (?, ?, ?, ?)",
			[
				(ingredient, item["reaction_term"], item["report_count"], fetched_at)
				for item in reactions
			],
		)
		conn.commit()
		stored += len(reactions)
		if reactions:
			logger.info("openFDA %s: stored %d reaction terms", ingredient, len(reactions))
		else:
			logger.warning(
				"openFDA reports no matches for %s; stored 0 reaction terms",
				ingredient,
			)

	return stored
