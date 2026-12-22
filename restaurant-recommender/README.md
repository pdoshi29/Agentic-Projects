# Restaurant Recommender

AI-powered restaurant recommendation service (Zomato use case). See [docs/ProblemStatement.md](docs/ProblemStatement.md), [docs/Architecture.md](docs/Architecture.md), and [docs/implementation-plan.md](docs/implementation-plan.md).

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env   # then fill in LLM_API_KEY
```

## Build the dataset

```powershell
python scripts/ingest.py                     # downloads zomato.csv (~570 MB) from Hugging Face once
python scripts/ingest.py --input zomato.csv  # or use a local copy
```

This writes `data/processed/restaurants.parquet` and `data/processed/metadata.json`. The app needs both files before it starts.

To regenerate the test fixture after changing ingestion logic:

```powershell
python scripts/ingest.py --input tests/fixtures/sample_raw.csv --data-path tests/fixtures/sample_restaurants.parquet --metadata-path tests/fixtures/sample_metadata.json
```

## Dataset notes

Source: [ManikaSaini/zomato-restaurant-recommendation](https://huggingface.co/datasets/ManikaSaini/zomato-restaurant-recommendation), a single `zomato.csv`.

- **Coverage: Bangalore only.** `location` holds 93 Bangalore localities (for example Indiranagar, BTM, Whitefield). `listed_in(city)` is not a city; it holds 30 Bangalore listing areas. Requests for other cities (Delhi, Mumbai, ...) cannot be served from this data.
- **Size:** 51,717 raw rows reduce to 12,431 unique restaurants. Each restaurant is repeated once per listing type and listing area it appears under.
- **Columns used:** `name`, `address`, `location`, `listed_in(city)`, `listed_in(type)`, `cuisines`, `approx_cost(for two people)`, `rate`, `votes`, `rest_type`, `online_order`, `book_table`, `dish_liked`, `url`. `reviews_list`, `menu_item`, and `phone` are not loaded.
- **Ratings:** formats `"4.1/5"` and `"4.1 /5"`, plus `"NEW"`, `"-"`, and blanks (stored as unrated). About 3,000 restaurants are unrated; rated values range from 1.8 to 4.9.
- **Cost for two:** strings such as `"1,200"`, from 40 to 6,000. Missing for 56 restaurants, which therefore have no budget tier. Tiers: low ≤ 500 (8,966), medium 501–1,200 (2,835), high > 1,200 (574).
- **Duplicates:** about 5,000 restaurants have conflicting ratings, votes, or costs across their duplicate rows (scraped at different times). The row with the most votes is kept; listing types and areas are merged.
- **Encoding:** some names were mis-decoded several times (for example `Café` appearing as `CafÃÂÂ©`). Ingestion repairs these.
- **Cuisines:** 107 distinct values after normalizing to lowercase.
- **Dropped rows:** 45 rows missing location or cuisines.

## Try deterministic recommendations (Milestone M1, no LLM)

```powershell
python scripts/demo_fallback.py
python scripts/demo_fallback.py --location BTM --budget low --cuisine biryani --min-rating 4.0
```

## LLM recommendations with Groq (Milestone M2)

1. Create a key at <https://console.groq.com/keys>.
2. Put it in `.env` (never commit this file):

   ```
   LLM_PROVIDER=groq
   LLM_MODEL=openai/gpt-oss-120b
   LLM_API_KEY=gsk_...
   ```

3. Run the demo (`--show-prompt` prints the exact prompt sent to the model):

   ```powershell
   python scripts/demo_recommend.py
   python scripts/demo_recommend.py --location BTM --budget low --cuisine biryani --show-prompt
   ```

The output shows `Source: llm` when Groq answered. If the key is missing, or the call fails
(timeout, rate limit, invalid JSON after one repair attempt), the same request is served by the
deterministic ranking and shows `Source: fallback`. The LLM can only pick from the candidate IDs it
was given; names, ratings and costs are always taken from the dataset.

Prompts live in `app/llm/prompts/v1/`. To try a smaller/faster model, set
`LLM_MODEL=openai/gpt-oss-20b` (or `LLM_REASONING_EFFORT=low`).

## Checks

```powershell
ruff check .
mypy app tests scripts
pytest                 # offline; the LLM is mocked
pytest -m live         # calls Groq for real; needs LLM_API_KEY
```
