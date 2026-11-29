import os

from dotenv import load_dotenv
from google import genai

load_dotenv()

api_key = os.getenv("GEMINI_API_KEY")

if not api_key:
    raise SystemExit("GEMINI_API_KEY is missing from .env")

client = genai.Client(api_key=api_key)
response = client.models.generate_content(
    model="gemini-3.5-flash-lite",
    contents="Reply with exactly 'Hello, World!'",
)
print(response.text)
# for model in client.models.list():
#     name = model.name.removeprefix("models/")
#     actions = getattr(model, "supported_actions", [])
#     print(name, actions)