"""Check that your Gemini key works for FairClick. Never prints the key."""
import os
import re
import sys

from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()
KEY = os.environ.get("GEMINI_API_KEY", "")
EMBED_MODEL = os.environ.get("FAIRCLICK_EMBED_MODEL", "gemini-embedding-001")
LLM_MODEL = os.environ.get("FAIRCLICK_LLM_MODEL", "gemini-3.8-flash")


def why(exc):
    code = getattr(exc, "code", "")
    msg = str(getattr(exc, "message", None) or exc)
    if KEY:
        msg = msg.replace(KEY, "***")
    msg = re.sub(r"AIza[0-9A-Za-z_\-]{10,}", "***", msg)
    return f"{type(exc).__name__} {code}: {' '.join(msg.split())[:300]}"


if not KEY:
    sys.exit("FAIL  GEMINI_API_KEY is not set. Put it in the .env file next to app.py.")
print(f"OK    key found ({len(KEY)} characters)")
client = genai.Client(api_key=KEY)

print("\nModels this key can use:")
try:
    emb, gen = [], []
    for m in client.models.list():
        name = (m.name or "").replace("models/", "")
        actions = getattr(m, "supported_actions", None) or []
        if "embedContent" in actions:
            emb.append(name)
        if "generateContent" in actions and "flash" in name:
            gen.append(name)
    print("  embedding:", ", ".join(sorted(emb)) or "(none)")
    print("  flash LLM:", ", ".join(sorted(gen)) or "(none)")
except Exception as exc:
    print("FAIL  could not list models:", why(exc))

print(f"\nEmbedding test with {EMBED_MODEL}:")
try:
    r = client.models.embed_content(
        model=EMBED_MODEL, contents=["Only 2 left in stock"],
        config=types.EmbedContentConfig(task_type="RETRIEVAL_DOCUMENT", output_dimensionality=768))
    print("OK    vector length", len(r.embeddings[0].values))
except Exception as exc:
    print("FAIL ", why(exc))

print(f"\nLLM test with {LLM_MODEL}:")
try:
    r = client.models.generate_content(
        model=LLM_MODEL, contents='Reply with JSON {"ok": true}',
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
            temperature=0.0))
    print("OK    model answered:", (r.text or "").strip()[:80])
except Exception as exc:
    print("FAIL ", why(exc))
    print("\nBatch embedding test (70 texts in one request, like FairClick's knowledge base):")
try:
    texts = [f"test sentence number {i} about a checkout page" for i in range(70)]
    r = client.models.embed_content(
        model=EMBED_MODEL, contents=texts,
        config=types.EmbedContentConfig(task_type="RETRIEVAL_DOCUMENT", output_dimensionality=768))
    print("OK    got", len(r.embeddings), "vectors")
except Exception as exc:
    print("FAIL ", why(exc))