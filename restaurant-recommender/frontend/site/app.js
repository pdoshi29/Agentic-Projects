const resultsEl = document.getElementById("results");
const detailEl = document.getElementById("detail");
const statusEl = document.getElementById("status");
const scopeEl = document.getElementById("scope");
const form = document.getElementById("filters");
const locationEl = document.getElementById("location");
const cuisineEl = document.getElementById("cuisine");

let items = [];
let selectedId = null;
let busy = false;

function money(value) {
  if (value == null) return "Cost not listed";
  return `₹${value.toLocaleString("en-IN")} for two`;
}

function ratingText(value) {
  if (value == null) return "Unrated";
  return `${value.toFixed(1)} rating`;
}

function setStatus(text) {
  statusEl.textContent = text;
}

function renderDetail(item) {
  detailEl.replaceChildren();
  if (!item) {
    const heading = document.createElement("h2");
    heading.textContent = "Choose a restaurant";
    const copy = document.createElement("p");
    copy.textContent = "Select a place from the list to see its rating, cost, and why it fits.";
    detailEl.append(heading, copy);
    return;
  }

  const heading = document.createElement("h2");
  heading.textContent = item.name;
  const explanation = document.createElement("p");
  explanation.textContent = item.explanation || "No explanation was returned for this place.";

  const facts = document.createElement("ul");
  facts.className = "facts";
  const rows = [
    ["Cuisine", item.cuisines || "Not listed"],
    ["Rating", ratingText(item.rating)],
    ["Cost", money(item.estimated_cost_for_two)],
    ["Area", item.location || "Not listed"],
    ["Address", item.address || "Not listed"],
  ];
  for (const [label, value] of rows) {
    const row = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = label;
    const fact = document.createElement("strong");
    fact.textContent = value;
    row.append(name, fact);
    facts.append(row);
  }

  detailEl.append(heading, explanation, facts);
}

function renderResults() {
  resultsEl.replaceChildren();
  if (!items.length) {
    const empty = document.createElement("p");
    empty.textContent = "No restaurants match these filters.";
    resultsEl.append(empty);
    renderDetail(null);
    return;
  }

  for (const item of items) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "result";
    button.dataset.id = item.restaurant_id;
    if (item.restaurant_id === selectedId) button.setAttribute("aria-current", "true");

    const name = document.createElement("strong");
    name.textContent = `${item.rank}. ${item.name}`;
    const meta = document.createElement("span");
    meta.textContent = `${item.location} · ${ratingText(item.rating)} · ${money(item.estimated_cost_for_two)}`;
    button.append(name, meta);
    button.addEventListener("click", () => {
      selectedId = item.restaurant_id;
      renderResults();
      renderDetail(item);
      button.focus();
    });
    resultsEl.append(button);
  }

  const current = items.find((item) => item.restaurant_id === selectedId) || items[0];
  selectedId = current.restaurant_id;
  renderDetail(current);
  const active = resultsEl.querySelector(`[data-id="${CSS.escape(selectedId)}"]`);
  if (active) active.setAttribute("aria-current", "true");
}

function fillSelect(select, values, placeholder) {
  select.replaceChildren();
  if (placeholder) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = placeholder;
    select.append(option);
  }
  for (const value of values) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    select.append(option);
  }
}

async function readError(response) {
  try {
    const body = await response.json();
    if (body && body.detail) return String(body.detail);
  } catch {
    return "The restaurant service did not answer.";
  }
  return "The restaurant service did not answer.";
}

async function loadCatalogue() {
  const response = await fetch("/api/v1/metadata");
  if (!response.ok) throw new Error(await readError(response));
  const meta = await response.json();
  fillSelect(locationEl, meta.locations || [], null);
  if ([...locationEl.options].some((option) => option.value === "Indiranagar")) {
    locationEl.value = "Indiranagar";
  }
  fillSelect(cuisineEl, meta.cuisines || [], "Any cuisine");
  scopeEl.textContent = `${meta.city} · ${Number(meta.row_count).toLocaleString("en-IN")} restaurants`;
  items = meta.featured || [];
  selectedId = items[0] ? items[0].restaurant_id : null;
  renderResults();
  setStatus("Showing featured restaurants. Set filters, then find restaurants.");
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy) return;
  busy = true;
  setStatus("Finding restaurants.");
  const payload = {
    location: locationEl.value,
    min_rating: Number(document.getElementById("min_rating").value),
    top_k: 5,
  };
  const budget = document.getElementById("budget").value;
  const cuisine = cuisineEl.value;
  const preferences = document.getElementById("preferences").value.trim();
  if (budget) payload.budget = budget;
  if (cuisine) payload.cuisines = [cuisine];
  if (preferences) payload.additional_preferences = preferences;

  try {
    const response = await fetch("/api/v1/recommendations", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload),
    });
    if (!response.ok) throw new Error(await readError(response));
    const body = await response.json();
    items = body.recommendations || [];
    selectedId = items[0] ? items[0].restaurant_id : null;
    renderResults();
    if (body.message) setStatus(body.message);
    else if (body.summary) setStatus(body.summary);
    else setStatus(`${items.length} restaurants for ${body.resolved_location || payload.location}.`);
  } catch (error) {
    setStatus(error.message || "The search could not be completed.");
  } finally {
    busy = false;
  }
});

loadCatalogue().catch((error) => {
  setStatus(error.message || "The catalogue could not be loaded.");
});
