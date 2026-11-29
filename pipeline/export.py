"""Export the required five-column classification CSV."""
import csv
from pathlib import Path


def export_classified_comments(conn, output_path="output/classified_comments.csv"):
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = conn.execute(
        "SELECT c.comment_id, a.topic, a.sentiment, a.side_effect_flag, a.reason "
        "FROM comments c JOIN comment_analysis a USING (comment_id) ORDER BY c.comment_id"
    )
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["comment_id", "topic", "sentiment", "side_effect_flag", "reason"])
        for comment_id, topic, sentiment, flag, reason in rows:
            writer.writerow([comment_id, topic, sentiment, str(bool(flag)).lower(), reason])
    return path
