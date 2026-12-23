"use strict";

(function () {
  var PHOTO_BASE = "https://images.unsplash.com/photo-";
  var HERO_PHOTO = "1414235077428-338989a2e8c0";
  var RESULTS_PHOTO = "1517248135467-4c7edcad34c4";
  var DEFAULT_LOCATION = "Indiranagar";
  var ANY_BUDGET = "any";
  var MAX_PREFS = 300;
  var MAX_CUISINES = 10;
  var TRENDING_COUNT = 5;

  var PHOTO_POOLS = {
    biryani: ["1631515243349-e0cb75fb8d3a", "1563379091339-03b21ab4a4f8", "1603133872878-684f208fb84b"],
    north_indian: ["1585937421612-70a008356fbe", "1617692855027-33b14f061079", "1588166524941-3bf61a9c41db", "1606491956689-2ea866880c84"],
    south_indian: ["1589301760014-d929f3979dbc", "1630383249896-424e482df921", "1626777552726-4a6b54c97e46"],
    chinese: ["1525755662778-989d0524087e", "1512058564366-18510be2db19", "1563245372-f21724e3856d"],
    momos: ["1496116218417-1a781b1c416c", "1534422298391-e4f8c172dddb", "1563245372-f21724e3856d"],
    asian: ["1559847844-5315695dadae", "1504674900247-0877df9cc836", "1579584425555-c3ce17fd4351"],
    japanese: ["1579584425555-c3ce17fd4351", "1559847844-5315695dadae"],
    pizza: ["1513104890138-7c749659a591", "1565299624946-b28f40a0ae38", "1574071318508-1cdbab80d002"],
    burger: ["1568901346375-23c9450c58cd", "1550547660-d9450f859349"],
    dessert: ["1488477181946-6428a0291777", "1551024601-bec78aea704b", "1567620905732-2d1ec7ab7445"],
    cafe: ["1495474472287-4d71bcdd2085", "1509042239860-f550ce710b93", "1567620905732-2d1ec7ab7445"],
    healthy: ["1546069901-ba9599a7e63c", "1540189549336-e6e99c3679fe"],
    street: ["1601050690597-df0568f70950", "1610192244261-3f33de3f55e4", "1606491956689-2ea866880c84"],
    default: ["1476224203421-9ac39bcb3327", "1504674900247-0877df9cc836", "1482049016688-2d3e1b311543", "1540189549336-e6e99c3679fe"]
  };

  var PHOTO_KEYWORDS = [
    ["biryani", "biryani"], ["hyderabadi", "biryani"],
    ["pizza", "pizza"], ["italian", "pizza"],
    ["burger", "burger"], ["fast food", "burger"], ["american", "burger"],
    ["momos", "momos"], ["tibetan", "momos"],
    ["chinese", "chinese"],
    ["japanese", "japanese"], ["sushi", "japanese"],
    ["thai", "asian"], ["asian", "asian"], ["korean", "asian"], ["seafood", "asian"],
    ["south indian", "south_indian"], ["kerala", "south_indian"], ["andhra", "south_indian"], ["chettinad", "south_indian"], ["mangalorean", "south_indian"],
    ["north indian", "north_indian"], ["mughlai", "north_indian"], ["kebab", "north_indian"], ["bbq", "north_indian"],
    ["street food", "street"], ["chaat", "street"], ["rolls", "street"],
    ["dessert", "dessert"], ["bakery", "dessert"], ["ice cream", "dessert"], ["mithai", "dessert"],
    ["cafe", "cafe"], ["coffee", "cafe"], ["beverages", "cafe"], ["tea", "cafe"],
    ["juices", "healthy"], ["salad", "healthy"], ["healthy", "healthy"]
  ];

  // Standard IEEE CRC32 so restaurant photo selection matches Python zlib.crc32 identically.
  var CRC_TABLE = (function () {
    var table = new Uint32Array(256);
    for (var i = 0; i < 256; i++) {
      var c = i;
      for (var k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
      table[i] = c >>> 0;
    }
    return table;
  })();

  function crc32(str) {
    var bytes = new TextEncoder().encode(str);
    var crc = 0xFFFFFFFF;
    for (var i = 0; i < bytes.length; i++) {
      crc = CRC_TABLE[(crc ^ bytes[i]) & 0xFF] ^ (crc >>> 8);
    }
    return (crc ^ 0xFFFFFFFF) >>> 0;
  }

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatNumber(n) {
    return Number(n || 0).toLocaleString("en-US");
  }

  function titleCase(str) {
    return String(str || "").replace(/\b\w/g, function (ch) { return ch.toUpperCase(); });
  }

  function formatRating(rating, votes) {
    if (rating == null) return "Not rated";
    var text = Number(rating).toFixed(1) + "/5";
    if (votes) text += " (" + formatNumber(votes) + " votes)";
    return text;
  }

  function formatCost(cost) {
    if (!cost || cost <= 0) return "Cost not available";
    return "₹" + formatNumber(cost) + " for two";
  }

  function budgetLabel(tier, budgetTiers) {
    if (!tier || tier === ANY_BUDGET) return "Any budget";
    var bounds = (budgetTiers && budgetTiers[tier]) || {};
    var low = bounds.min, high = bounds.max;
    var name = titleCase(tier);
    if (low == null && high != null) return name + " (up to ₹" + formatNumber(high) + ")";
    if (high == null && low != null) return name + " (₹" + formatNumber(low) + "+)";
    if (low != null && high != null) return name + " (₹" + formatNumber(low) + "–₹" + formatNumber(high) + ")";
    return name;
  }

  function directionsUrl(item, city) {
    var parts = [item.name || "", item.location || "", city || "Bangalore"].filter(Boolean);
    return "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(parts.join(", "));
  }

  function photoUrl(photoId, width) {
    return PHOTO_BASE + photoId + "?auto=format&fit=crop&w=" + (width || 800) + "&q=70";
  }

  function imgHtml(photoId, alt, width, eager) {
    var attr = eager ? 'fetchpriority="high"' : 'loading="lazy"';
    return '<img src="' + esc(photoUrl(photoId, width)) + '" alt="' + esc(alt) + '" ' + attr + ' referrerpolicy="no-referrer">';
  }

  function photoPools(cuisines, restType) {
    var parts = String(cuisines || "").split(",").map(function (s) { return s.trim().toLowerCase(); }).filter(Boolean);
    if (restType) parts.push(String(restType).toLowerCase());
    var names = [];
    parts.forEach(function (part) {
      for (var i = 0; i < PHOTO_KEYWORDS.length; i++) {
        var kw = PHOTO_KEYWORDS[i][0], pool = PHOTO_KEYWORDS[i][1];
        var re = new RegExp("\\b" + kw.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
        if (re.test(part)) {
          if (names.indexOf(pool) === -1) names.push(pool);
          break;
        }
      }
    });
    if (names.indexOf("default") === -1) names.push("default");
    return names.map(function (n) { return PHOTO_POOLS[n]; });
  }

  function foodPhotoId(item, avoid) {
    var pools = photoPools(item.cuisines, item.rest_type);
    var seed = String(item.restaurant_id || item.name || "");
    var start = crc32(seed);
    var taken = new Set(avoid || []);
    for (var p = 0; p < pools.length; p++) {
      var pool = pools[p];
      for (var offset = 0; offset < pool.length; offset++) {
        var candidate = pool[(start + offset) % pool.length];
        if (!taken.has(candidate)) return candidate;
      }
    }
    return pools[0][start % pools[0].length];
  }

  // ---------------------------- State ----------------------------
  var state = {
    view: "home",
    metadata: null,
    location: DEFAULT_LOCATION,
    budget: ANY_BUDGET,
    cuisines: [],
    min_rating: 0.0,
    top_k: 5,
    preferences: "",
    lastPayload: null,
    lastShelfNonce: null,
    busy: false
  };

  // ---------------------------- DOM refs ----------------------------
  var navLinks = document.getElementById("nav-links");
  var navCity = document.getElementById("nav-city");
  var brandHome = document.getElementById("brand-home");
  var bootError = document.getElementById("boot-error");
  var homeView = document.getElementById("home-view");
  var resultsView = document.getElementById("results-view");
  var heroSlot = document.getElementById("hero-slot");
  var homeFormSlot = document.getElementById("home-form-slot");
  var resultsFormSlot = document.getElementById("results-form-slot");
  var presetsWrap = document.getElementById("presets-wrap");
  var presetsRow = document.getElementById("presets-row");
  var shelfSub = document.getElementById("shelf-sub");
  var trendingSlot = document.getElementById("trending-slot");
  var aboutSlot = document.getElementById("about-slot");
  var resultsOutput = document.getElementById("results-output");
  var backHomeBtn = document.getElementById("back-home-btn");
  var refineExpander = document.getElementById("refine-expander");

  var searchForm = document.getElementById("search-form");
  var locInput = document.getElementById("loc-input");
  var locList = document.getElementById("loc-list");
  var budgetSelect = document.getElementById("budget-select");
  var cuisineBox = document.getElementById("cuisine-box");
  var cuisineTags = document.getElementById("cuisine-tags");
  var cuisineInput = document.getElementById("cuisine-input");
  var cuisineList = document.getElementById("cuisine-list");
  var ratingRange = document.getElementById("rating-range");
  var ratingVal = document.getElementById("rating-val");
  var topkInput = document.getElementById("topk-input");
  var topkDec = document.getElementById("topk-dec");
  var topkInc = document.getElementById("topk-inc");
  var prefsInput = document.getElementById("prefs-input");
  var submitBtn = document.getElementById("submit-btn");
  var submitLabel = document.getElementById("submit-label");

  // ---------------------------- Markup builders ----------------------------
  function renderHomeSections(meta) {
    var city = String(meta.city || "Bangalore");
    var rows = Number(meta.row_count || 0);
    var scope = rows >= 1000 ? ("We search " + formatNumber(Math.floor(rows / 100) * 100) + "+ listings") : "We search every listing";
    navCity.textContent = city;
    shelfSub.textContent = "Turn the shelf, open a guide, and press Find spots to search " + city + " for that cuisine.";

    heroSlot.innerHTML =
      '<section class="pp-hero">' +
        '<div class="pp-hero-media">' + imgHtml(HERO_PHOTO, "A plated dish being served at a candlelit restaurant table", 1800, true) + '</div>' +
        '<h1 class="pp-title">' + esc(city) + ' restaurants, shortlisted for you</h1>' +
        '<p class="pp-hero-sub">Pick a neighbourhood, a budget and a cuisine. ' + esc(scope) + ' and tell you why each place fits.</p>' +
        '<div class="pp-hero-action"><a class="ts-button" href="#search"><span>Start your search</span></a></div>' +
      '</section>' +
      '<div id="search" class="pp-anchor"></div>';

    // Presets
    var presets = buildQuickPresets(meta);
    presetsRow.innerHTML = "";
    if (presets.length) {
      presetsWrap.hidden = false;
      presets.forEach(function (preset) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "pp-secondary-btn";
        btn.textContent = preset.label;
        btn.addEventListener("click", function () {
          state.location = preset.values.location;
          state.budget = preset.values.budget;
          state.cuisines = preset.values.cuisines.slice();
          state.min_rating = preset.values.min_rating;
          state.preferences = preset.values.preferences;
          syncFormFromState();
          runSearch(buildPayloadFromState());
        });
        presetsRow.appendChild(btn);
      });
    } else {
      presetsWrap.hidden = true;
    }

    // Trending
    var featured = Array.isArray(meta.featured) ? meta.featured.slice(0, TRENDING_COUNT) : [];
    if (featured.length) {
      var used = [];
      var cards = featured.map(function (item) {
        var pid = foodPhotoId(item, used);
        used.push(pid);
        return trendingCardHtml(item, pid, city);
      }).join("");
      trendingSlot.innerHTML =
        '<div id="trending" class="pp-anchor"></div>' +
        '<div class="pp-sec-head">' +
          '<h2 class="pp-sec-title">Trending in ' + esc(city) + '</h2>' +
          '<p class="pp-sec-sub">Ranked by popularity and rating, one per cuisine. Open a place to see it on Google Maps.</p>' +
        '</div>' +
        '<ol class="pp-tgrid">' + cards + '</ol>';
    } else {
      trendingSlot.innerHTML = "";
    }

    // About
    var rounded = rows >= 1000 ? Math.floor(rows / 100) * 100 : rows;
    var locs = (meta.locations || []).length;
    var cuisineCount = (meta.cuisines || []).length;
    aboutSlot.innerHTML =
      '<div id="about" class="pp-anchor"></div>' +
      '<section class="pp-about">' +
        '<div class="pp-about-intro">' +
          '<h2 class="pp-sec-title">About PlatePick</h2>' +
          '<p class="pp-about-text">PlatePick is a restaurant guide for ' + esc(city) + '. Instead of endless lists, you say what you feel like and get a short list of places, each with a reason attached.</p>' +
          '<div class="pp-stats">' +
            '<div class="pp-stat"><div class="pp-stat-num">' + esc(formatNumber(rounded) + "+") + '</div><div class="pp-stat-lbl">Restaurants listed</div></div>' +
            '<div class="pp-stat"><div class="pp-stat-num">' + esc(String(locs)) + '</div><div class="pp-stat-lbl">Neighbourhoods</div></div>' +
            '<div class="pp-stat"><div class="pp-stat-num">' + esc(String(cuisineCount)) + '</div><div class="pp-stat-lbl">Cuisines</div></div>' +
          '</div>' +
        '</div>' +
        '<dl class="pp-features">' +
          '<div class="pp-feature"><dt class="pp-feature-title">Picks that fit you</dt><dd class="pp-feature-text">Every suggestion matches your neighbourhood, budget, cuisine and rating. We never quietly bend your filters.</dd></div>' +
          '<div class="pp-feature"><dt class="pp-feature-title">Know why, not just what</dt><dd class="pp-feature-text">Each pick comes with a short note on why it suits you: the dishes people love, the price, the vibe.</dd></div>' +
          '<div class="pp-feature"><dt class="pp-feature-title">Every neighbourhood</dt><dd class="pp-feature-text">From Indiranagar cafés to Koramangala biryani joints, we cover ' + esc(String(locs)) + ' localities across ' + esc(city) + '.</dd></div>' +
        '</dl>' +
      '</section>';
  }

  function trendingCardHtml(item, photoId, city) {
    var rank = Number(item.rank || 1);
    var name = String(item.name || "Restaurant");
    var cuisines = String(item.cuisines || "").split(",").map(function (c) { return c.trim(); }).filter(Boolean).slice(0, 2).join(", ");
    var loc = String(item.location || "");
    var meta = [cuisines, loc].filter(Boolean).join(" · ");
    var facts = [];
    if (typeof item.rating === "number") {
      var votesText = item.votes ? (" from " + formatNumber(item.votes) + " ratings") : "";
      facts.push('<span class="pp-star" aria-hidden="true">★</span> ' + item.rating.toFixed(1) + esc(votesText));
    }
    facts.push(esc(formatCost(item.estimated_cost_for_two)));
    var dishes = String(item.dish_liked || "").split(",").map(function (d) { return d.trim(); }).filter(Boolean).slice(0, 2);
    var dishLine = dishes.length ? ('<div class="pp-tdish">Try the ' + esc(dishes.join(" and ")) + '</div>') : "";
    var mediaWidth = rank === 1 ? 1000 : 600;
    var link = '<a class="pp-tlink" href="' + esc(directionsUrl(item, city)) + '" target="_blank" rel="noopener noreferrer" aria-label="' + esc(name + ", ranked " + rank + ", open in Google Maps") + '">' + esc(name) + '</a>';

    return (
      '<li class="pp-tcard">' +
        '<div class="pp-tmedia">' + imgHtml(photoId, "Food at " + name, mediaWidth, false) +
          '<span class="pp-trank" aria-hidden="true">#' + rank + '</span></div>' +
        '<div class="pp-tbody">' +
          '<div class="pp-tname">' + link + '</div>' +
          '<div class="pp-tmeta">' + esc(meta) + '</div>' +
          '<div class="pp-tfacts">' + facts.join(" · ") + '</div>' +
          dishLine +
        '</div>' +
      '</li>'
    );
  }

  function buildQuickPresets(meta) {
    var locations = meta.locations || [];
    var cuisinesSet = new Set(meta.cuisines || []);
    if (!locations.length) return [];

    function pickLoc(pref) { return locations.indexOf(pref) !== -1 ? pref : locations[0]; }
    function pickCuisines(list) { return list.filter(function (c) { return cuisinesSet.has(c); }); }

    var ind = pickLoc("Indiranagar");
    var kor = pickLoc("Koramangala 5th Block");
    var btm = pickLoc("BTM");
    return [
      {
        label: "Biryani in " + ind,
        values: { location: ind, budget: ANY_BUDGET, cuisines: pickCuisines(["biryani", "north indian"]).slice(0, 1), min_rating: 4.0, preferences: "popular dinner spot" }
      },
      {
        label: "Cosy cafés in " + kor.replace(/ 5th Block$/, ""),
        values: { location: kor, budget: "medium", cuisines: pickCuisines(["cafe"]), min_rating: 4.0, preferences: "cozy vibe, good coffee" }
      },
      {
        label: "Under ₹500 in " + btm,
        values: { location: btm, budget: "low", cuisines: [], min_rating: 3.5, preferences: "quick service, great value" }
      },
      {
        label: "Date night in " + ind,
        values: { location: ind, budget: "high", cuisines: [], min_rating: 4.0, preferences: "weekend dinner, table booking" }
      }
    ];
  }

  // ---------------------------- Form controls ----------------------------
  function populateFormOptions(meta) {
    var tiers = meta.budget_tiers || {};
    Array.from(budgetSelect.options).forEach(function (opt) {
      opt.textContent = budgetLabel(opt.value, tiers);
    });
    var locs = meta.locations || [];
    if (locs.length && locs.indexOf(state.location) === -1) {
      state.location = locs.indexOf(DEFAULT_LOCATION) !== -1 ? DEFAULT_LOCATION : locs[0];
    }
    syncFormFromState();
  }

  function syncFormFromState() {
    locInput.value = state.location || "";
    budgetSelect.value = state.budget || ANY_BUDGET;
    ratingRange.value = String(state.min_rating);
    ratingVal.textContent = Number(state.min_rating).toFixed(1);
    topkInput.value = String(state.top_k);
    prefsInput.value = state.preferences || "";
    renderCuisineTags();
  }

  function setBusy(busy) {
    state.busy = busy;
    submitBtn.disabled = busy;
    locInput.disabled = busy;
    budgetSelect.disabled = busy;
    cuisineInput.disabled = busy;
    ratingRange.disabled = busy;
    topkInput.disabled = busy;
    prefsInput.disabled = busy;
    submitLabel.textContent = busy ? "Finding your table…" : "Find restaurants";
  }

  function renderCuisineTags() {
    cuisineTags.innerHTML = "";
    state.cuisines.forEach(function (c) {
      var tag = document.createElement("span");
      tag.className = "pp-tag";
      tag.appendChild(document.createTextNode(titleCase(c)));
      var btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("aria-label", "Remove " + titleCase(c));
      btn.textContent = "×";
      btn.addEventListener("click", function (ev) {
        ev.stopPropagation();
        state.cuisines = state.cuisines.filter(function (x) { return x !== c; });
        renderCuisineTags();
      });
      tag.appendChild(btn);
      cuisineTags.appendChild(tag);
    });
    cuisineInput.placeholder = state.cuisines.length ? "" : "Any cuisine";
  }

  function renderLocationDropdown(query) {
    var locs = (state.metadata && state.metadata.locations) || [];
    var q = String(query || "").trim().toLowerCase();
    var matches = locs.filter(function (loc) { return !q || loc.toLowerCase().indexOf(q) !== -1; });
    locList.innerHTML = "";
    if (!matches.length) {
      var li = document.createElement("li");
      li.className = "pp-empty-opt";
      li.textContent = "No matching neighbourhood — submit to see nearby suggestions";
      locList.appendChild(li);
    } else {
      matches.forEach(function (loc) {
        var li = document.createElement("li");
        li.textContent = loc;
        if (loc === state.location) li.classList.add("is-selected");
        li.addEventListener("mousedown", function (ev) {
          ev.preventDefault();
          state.location = loc;
          locInput.value = loc;
          locList.hidden = true;
        });
        locList.appendChild(li);
      });
    }
    locList.hidden = false;
  }

  function renderCuisineDropdown(query) {
    var all = (state.metadata && state.metadata.cuisines) || [];
    var q = String(query || "").trim().toLowerCase();
    var matches = all.filter(function (c) { return !q || c.toLowerCase().indexOf(q) !== -1; });
    cuisineList.innerHTML = "";
    if (!matches.length) {
      var li = document.createElement("li");
      li.className = "pp-empty-opt";
      li.textContent = "No matching cuisine";
      cuisineList.appendChild(li);
    } else {
      matches.forEach(function (c) {
        var selected = state.cuisines.indexOf(c) !== -1;
        var li = document.createElement("li");
        if (selected) li.classList.add("is-selected");
        li.innerHTML = "<span>" + esc(titleCase(c)) + "</span>" + (selected ? "<span>✓</span>" : "");
        li.addEventListener("mousedown", function (ev) {
          ev.preventDefault();
          if (selected) {
            state.cuisines = state.cuisines.filter(function (x) { return x !== c; });
          } else if (state.cuisines.length < MAX_CUISINES) {
            state.cuisines.push(c);
          }
          cuisineInput.value = "";
          renderCuisineTags();
          renderCuisineDropdown("");
        });
        cuisineList.appendChild(li);
      });
    }
    cuisineList.hidden = false;
  }

  locInput.addEventListener("focus", function () { renderLocationDropdown(""); });
  locInput.addEventListener("input", function () {
    state.location = locInput.value;
    renderLocationDropdown(locInput.value);
  });
  locInput.addEventListener("blur", function () {
    setTimeout(function () { locList.hidden = true; }, 140);
  });

  cuisineBox.addEventListener("click", function () { cuisineInput.focus(); });
  cuisineInput.addEventListener("focus", function () { renderCuisineDropdown(cuisineInput.value); });
  cuisineInput.addEventListener("input", function () { renderCuisineDropdown(cuisineInput.value); });
  cuisineInput.addEventListener("keydown", function (ev) {
    if (ev.key === "Backspace" && !cuisineInput.value && state.cuisines.length) {
      state.cuisines.pop();
      renderCuisineTags();
      renderCuisineDropdown("");
    }
  });
  cuisineInput.addEventListener("blur", function () {
    setTimeout(function () {
      cuisineInput.value = "";
      cuisineList.hidden = true;
    }, 150);
  });

  budgetSelect.addEventListener("change", function () { state.budget = budgetSelect.value; });
  ratingRange.addEventListener("input", function () {
    state.min_rating = parseFloat(ratingRange.value) || 0;
    ratingVal.textContent = state.min_rating.toFixed(1);
  });
  topkInput.addEventListener("change", function () {
    var v = Math.max(1, Math.min(10, parseInt(topkInput.value, 10) || 5));
    state.top_k = v;
    topkInput.value = String(v);
  });
  topkDec.addEventListener("click", function () {
    state.top_k = Math.max(1, (parseInt(topkInput.value, 10) || 5) - 1);
    topkInput.value = String(state.top_k);
  });
  topkInc.addEventListener("click", function () {
    state.top_k = Math.min(10, (parseInt(topkInput.value, 10) || 5) + 1);
    topkInput.value = String(state.top_k);
  });
  prefsInput.addEventListener("input", function () {
    state.preferences = prefsInput.value.slice(0, MAX_PREFS);
  });

  function buildPayloadFromState() {
    var loc = String(locInput.value || state.location || "").trim();
    state.location = loc;
    var payload = {
      location: loc,
      cuisines: state.cuisines.slice(),
      min_rating: Number(state.min_rating),
      top_k: Number(state.top_k)
    };
    if (state.budget && state.budget !== ANY_BUDGET) payload.budget = state.budget;
    var cleaned = String(state.preferences || "").trim().slice(0, MAX_PREFS);
    if (cleaned) payload.additional_preferences = cleaned;
    return payload;
  }

  searchForm.addEventListener("submit", function (ev) {
    ev.preventDefault();
    if (state.busy) return;
    var payload = buildPayloadFromState();
    if (!payload.location) {
      locInput.focus();
      return;
    }
    refineExpander.open = false;
    runSearch(payload);
  });

  // ---------------------------- View switching ----------------------------
  function setView(view) {
    state.view = view;
    searchForm.hidden = false;
    if (view === "results") {
      homeView.hidden = true;
      resultsView.hidden = false;
      navLinks.hidden = true;
      resultsFormSlot.appendChild(searchForm);
      window.scrollTo({ top: 0, behavior: "smooth" });
    } else {
      resultsView.hidden = true;
      homeView.hidden = false;
      navLinks.hidden = false;
      homeFormSlot.appendChild(searchForm);
    }
  }

  backHomeBtn.addEventListener("click", function () { setView("home"); });
  brandHome.addEventListener("click", function () { setView("home"); });

  // ---------------------------- Search & Results rendering ----------------------------
  function loadingHtml() {
    return (
      '<div class="pp-loading">Finding your perfect table…</div>' +
      '<div class="pp-skeleton"></div><div class="pp-skeleton"></div><div class="pp-skeleton"></div>'
    );
  }

  function searchChips(payload, budgetTiers) {
    if (!payload) return [];
    var chips = [budgetLabel(payload.budget || ANY_BUDGET, budgetTiers)];
    var cuisines = (payload.cuisines || []).map(titleCase);
    chips.push(cuisines.length ? cuisines.join(", ") : "Any cuisine");
    if (payload.min_rating) chips.push("★ " + Number(payload.min_rating).toFixed(1) + "+");
    if (payload.additional_preferences) chips.push("“" + payload.additional_preferences + "”");
    return chips;
  }

  function cardHtml(item, photoId, city) {
    var rank = Number(item.rank || 0);
    var top = rank === 1;
    var cuisines = String(item.cuisines || "");
    var rating = item.rating;
    var name = String(item.name || "Unnamed restaurant");
    var photo = photoId || foodPhotoId(item, []);

    var placeParts = [item.location, item.address].filter(Boolean).map(esc);
    var place = placeParts.join(" · ");
    var chips = cuisines.split(",").map(function (c) { return c.trim(); }).filter(Boolean).slice(0, 4).map(function (c) {
      return '<span class="pp-chip">' + esc(c) + '</span>';
    });
    if (!chips.length) chips.push('<span class="pp-chip">Cuisine not listed</span>');
    if (item.online_order) chips.push('<span class="pp-chip pp-ok">✓ Online order</span>');
    if (item.book_table) chips.push('<span class="pp-chip pp-ok">✓ Table booking</span>');

    var ratingClass = rating != null ? "pp-rating" : "pp-rating pp-unrated";
    var star = rating != null ? '<span class="pp-star" aria-hidden="true">★</span>' : "";
    var ratingText = esc(formatRating(rating, item.votes));
    var costText = esc(formatCost(item.estimated_cost_for_two));
    var link = '<a class="pp-link" href="' + esc(directionsUrl(item, city)) + '" target="_blank" rel="noopener noreferrer" aria-label="Directions to ' + esc(name) + '">Get directions</a>';

    var locParts = [];
    if (top) locParts.push('<span class="pp-top-label">Top pick</span>');
    if (place) locParts.push(place);

    var dishes = String(item.dish_liked || "").trim();
    var dishMarkup = dishes ? ('<div class="pp-dishes"><span>Popular dishes:</span> ' + esc(dishes) + '</div>') : "";

    return (
      '<div class="pp-card' + (top ? ' pp-top' : '') + '">' +
        '<div class="pp-visual">' + imgHtml(photo, "Food at " + name, 700, false) + '</div>' +
        '<div class="pp-body">' +
          '<div class="pp-head"><div style="min-width:0">' +
            (locParts.length ? ('<div class="pp-loc">' + locParts.join(" · ") + '</div>') : '') +
            '<h3 class="pp-name">' + esc(name) + '</h3>' +
            (item.rest_type ? ('<div class="pp-sub">' + esc(item.rest_type) + '</div>') : '') +
          '</div><span class="' + ratingClass + '">' + star + ratingText + '</span></div>' +
          '<div class="pp-chips">' + chips.join("") + '</div>' +
          '<div class="pp-why"><div class="pp-why-label">Why it fits</div>' +
            '<div class="pp-why-text">' + esc(item.explanation || "") + '</div></div>' +
          dishMarkup +
          '<div class="pp-foot"><span class="pp-cost">' + costText + '</span>' + link + '</div>' +
        '</div>' +
      '</div>'
    );
  }

  function renderResults(data, payload) {
    var meta = data.meta || {};
    var recs = data.recommendations || [];
    var budgetTiers = (state.metadata && state.metadata.budget_tiers) || {};
    var city = (state.metadata && state.metadata.city) || "Bangalore";
    var html = [];

    if (recs.length) {
      var location = data.resolved_location || payload.location || city;
      var chips = searchChips(payload, budgetTiers).map(function (c) {
        return '<span class="pp-hchip">' + esc(c) + '</span>';
      }).join("");
      var title = recs.length === 1 ? ("Top pick in " + esc(location)) : ("Top " + recs.length + " picks in " + esc(location));
      html.push(
        '<section class="pp-rhero">' +
          '<div class="pp-hero-media">' + imgHtml(RESULTS_PHOTO, "A restaurant dining room with set tables", 1800, true) + '</div>' +
          '<h1 class="pp-title pp-title-sm">' + title + '</h1>' +
          (chips ? ('<div class="pp-hchips">' + chips + '</div>') : '') +
        '</section>'
      );
      if (data.summary) {
        html.push(
          '<div class="pp-summary">' +
            '<div class="pp-summary-label">Why these picks</div>' +
            '<div class="pp-summary-text">' + esc(data.summary) + '</div>' +
          '</div>'
        );
      }
    }

    (data.warnings || []).forEach(function (w) {
      html.push('<div class="pp-alert pp-alert-info">' + esc(w) + '</div>');
    });

    if (meta.source === "fallback" && recs.length) {
      html.push(
        '<div class="pp-alert pp-alert-info">' +
          'Personalised notes are temporarily unavailable. Showing the top matches ranked by rating and popularity instead.' +
        '</div>'
      );
    }

    if (!recs.length) {
      var msg = data.message || "No restaurants matched all of your filters.";
      html.push(
        '<div class="pp-alert pp-alert-warn">' +
          '<strong>' + esc(msg) + '</strong><br><br>' +
          'We kept every filter exactly as you set it. Try a wider budget, a lower minimum rating, fewer cuisines, or a nearby neighbourhood.' +
        '</div>'
      );
      resultsOutput.innerHTML = html.join("");
      return;
    }

    if (data.message) {
      html.push(
        '<div class="pp-alert pp-alert-info">' +
          esc(data.message) + ' All your selected filters were kept strict.' +
        '</div>'
      );
    }

    var used = [];
    recs.forEach(function (item) {
      var pid = foodPhotoId(item, used);
      used.push(pid);
      html.push(cardHtml(item, pid, city));
    });

    var considered = Number(meta.candidates_considered || 0);
    if (considered) {
      html.push('<div class="pp-muted">Picked from ' + formatNumber(considered) + ' restaurants that matched your filters.</div>');
    }

    resultsOutput.innerHTML = html.join("");
  }

  function parseApiError(status, body, reqId) {
    body = (body && typeof body === "object") ? body : {};
    var code = body.error_code;
    var suggestions = Array.isArray(body.suggestions) ? body.suggestions.map(String) : [];
    var detail = body.detail;

    if (status === 404 && code === "location_not_found") {
      return { kind: "location_not_found", title: "We don't cover that area yet.", message: String(detail || ""), suggestions: suggestions, requestId: reqId };
    }
    if (status === 422 && code === "unknown_cuisine") {
      return { kind: "unknown_cuisine", title: "Unknown cuisine.", message: String(detail || ""), suggestions: suggestions, requestId: reqId };
    }
    if (status === 422) {
      var msgs = Array.isArray(detail) ? detail.map(function (e) {
        var loc = (e.loc || []).filter(function (p) { return p !== "body"; }).join(".") || "request";
        return loc + ": " + (e.msg || "invalid value");
      }).join("; ") : String(detail || "Some inputs are invalid.");
      return { kind: "validation", title: "Please check your inputs.", message: msgs, suggestions: [], requestId: reqId };
    }
    if (status === 503) {
      return { kind: "unavailable", title: "", message: String(detail || "The recommendation service is temporarily unavailable."), suggestions: [], requestId: reqId };
    }
    return { kind: "server", title: "", message: "Something went wrong on our side (HTTP " + status + "). Please try again.", suggestions: [], requestId: reqId };
  }

  function renderError(err) {
    resultsOutput.innerHTML = "";
    var box = document.createElement("div");
    box.className = "pp-alert pp-alert-error";
    box.innerHTML = (err.title ? ("<strong>" + esc(err.title) + "</strong> ") : "") + esc(err.message);
    resultsOutput.appendChild(box);

    if (err.suggestions && err.suggestions.length) {
      var wrap = document.createElement("div");
      wrap.className = "pp-suggestions";
      var label = document.createElement("span");
      label.style.color = "var(--pp-text-2)";
      label.style.fontSize = "14px";
      label.textContent = err.kind === "location_not_found" ? "Try one of these neighbourhoods:" : "Similar cuisines:";
      wrap.appendChild(label);

      err.suggestions.slice(0, 5).forEach(function (sug) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "pp-secondary-btn";
        btn.textContent = err.kind === "unknown_cuisine" ? titleCase(sug) : sug;
        btn.addEventListener("click", function () {
          if (err.kind === "location_not_found") {
            state.location = sug;
          } else {
            state.cuisines = [sug];
          }
          syncFormFromState();
          runSearch(buildPayloadFromState());
        });
        wrap.appendChild(btn);
      });
      resultsOutput.appendChild(wrap);
    }

    if (err.requestId) {
      var ref = document.createElement("div");
      ref.className = "pp-muted";
      ref.textContent = "Reference: " + err.requestId;
      resultsOutput.appendChild(ref);
    }
  }

  async function runSearch(payload) {
    state.lastPayload = payload;
    setView("results");
    setBusy(true);
    resultsOutput.innerHTML = loadingHtml();

    try {
      var resp = await fetch("/api/v1/recommendations", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "application/json" },
        body: JSON.stringify(payload)
      });
      var reqId = resp.headers.get("X-Request-ID");
      var body = null;
      try { body = await resp.json(); } catch (_) { body = null; }
      if (!resp.ok) {
        renderError(parseApiError(resp.status, body, reqId));
      } else if (!body || typeof body !== "object") {
        renderError({ kind: "server", title: "", message: "The API returned an invalid response.", suggestions: [], requestId: reqId });
      } else {
        renderResults(body, payload);
      }
    } catch (_) {
      renderError({
        kind: "connection",
        title: "",
        message: "Could not reach the recommendation API. Please check your connection and try again.",
        suggestions: []
      });
    } finally {
      setBusy(false);
    }
  }

  // ---------------------------- 3D Cuisine Shelf bridge ----------------------------
  window.addEventListener("message", function (event) {
    var msg = event && event.data;
    if (!msg || msg.type !== "streamlit:setComponentValue" || !msg.value) return;
    var val = msg.value;
    if (val.nonce != null && val.nonce === state.lastShelfNonce) return;
    state.lastShelfNonce = val.nonce;

    if (!state.metadata) return;
    var available = new Set(state.metadata.cuisines || []);
    var requested = (val.cuisines || []).map(function (c) { return String(c).trim().toLowerCase(); }).filter(Boolean);
    state.cuisines = requested.filter(function (c) { return available.has(c); }).slice(0, MAX_CUISINES);
    if (typeof val.min_rating === "number") state.min_rating = val.min_rating;
    if (typeof val.preferences === "string") state.preferences = val.preferences.slice(0, MAX_PREFS);
    syncFormFromState();
    runSearch(buildPayloadFromState());
  });

  // ---------------------------- Initial boot ----------------------------
  async function boot() {
    bootError.hidden = true;
    try {
      var resp = await fetch("/api/v1/metadata", { headers: { "Accept": "application/json" } });
      var body = null;
      try { body = await resp.json(); } catch (_) { body = null; }
      if (!resp.ok || !body || typeof body !== "object") {
        var detail = (body && body.detail) ? String(body.detail) : ("HTTP " + resp.status);
        throw new Error(detail);
      }
      state.metadata = body;
      populateFormOptions(body);
      renderHomeSections(body);
      setView("home");
    } catch (err) {
      homeView.hidden = true;
      resultsView.hidden = true;
      bootError.hidden = false;
      bootError.innerHTML =
        '<div class="pp-alert pp-alert-error">We couldn\'t load PlatePick right now. ' +
        esc(err && err.message ? err.message : "Could not reach /api/v1/metadata.") +
        '</div><button type="button" class="pp-secondary-btn" id="retry-boot-btn">↻ Retry</button>';
      document.getElementById("retry-boot-btn").addEventListener("click", boot);
    }
  }

  boot();
})();
