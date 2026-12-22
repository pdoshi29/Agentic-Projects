# Frontend Manual Test Checklist (Phase 5)

Start the API (`uvicorn app.main:app`) and the UI (`streamlit run frontend/streamlit_app.py`), then check each item.

## Inputs

- [ ] Location dropdown lists dataset localities, defaults to Indiranagar, and is searchable by typing (EC-FE-15).
- [ ] Budget offers Any / Low / Medium / High with ₹ ranges from `/metadata`.
- [ ] Cuisine multi-select lists dataset cuisines; empty means any cuisine.
- [ ] Minimum rating slider goes 0–5 in steps of 0.5.
- [ ] "Anything else?" box stops at 300 characters (EC-FE-14).
- [ ] Number of results accepts 1–10 only, default 5.

## Results

- [ ] Each card shows rank, name, cuisines, rating, cost for two, and the "Why" explanation.
- [ ] Delivery and table-booking badges appear only when true.
- [ ] Unrated restaurants show "Not rated"; missing cost shows "Cost not available" (EC-FE-08).
- [ ] Ratings show one decimal; cost shows as "₹1,200 for two" (EC-FE-11, EC-FE-12).
- [ ] AI summary appears at the top when present and is hidden when absent (EC-PAR-16).
- [ ] Long names and explanations wrap without breaking the layout (EC-FE-09).
- [ ] Explanation text with Markdown or HTML is shown literally (EC-FE-10).

## Notices and states

- [ ] Spinner shows while waiting; the button is disabled and reads "Finding restaurants..." (EC-FE-03, EC-FE-04).
- [ ] Strict filters (e.g. Basavanagudi, high budget, 4.5+) show the "filters were relaxed" notice with each change (EC-FE-06).
- [ ] With `LLM_API_KEY` removed and the API restarted, results show the "AI explanations are temporarily unavailable" notice (EC-FE-07).
- [ ] A search with no matches shows the empty-state message with suggestions (EC-FE-05).
- [ ] Repeating a search shows "served from cache" in the footer caption.
- [ ] Previous results stay visible until a new search finishes (EC-FE-13).

## Errors

- [ ] With the API stopped, the page shows "Could not load locations and cuisines" with a Retry button, and the form is hidden (EC-FE-01, EC-FE-02).
- [ ] Stopping the API after the page loads, then searching, shows a friendly connection error.
- [ ] A location error shows suggestion buttons; clicking one fills the Location field (EC-FE-17).
- [ ] Narrow browser window: sidebar collapses and the page stays usable (EC-FE-16).
