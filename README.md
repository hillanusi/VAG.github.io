# French Vocabulary Ebook: Sales Site + Sales Assistant

A sales page for the ebook, with **Camille**, a built-in chat assistant who sells it for you 24/7:

- Greets every visitor after 15 seconds and asks why they're learning French
- Answers questions about price, content, level, format, delivery, refunds and audio
- Handles objections ("too expensive", "why not Duolingo?", "I'm busy")
- Runs a free 5-question vocabulary quiz that ends with a buy button
- Puts a "Get it" button in front of the buyer at every chance

It runs entirely in the browser, with no server, no API key and no monthly cost.

## Setup (5 minutes)

1. Open **`config.js`** and replace the placeholders: title, your name, price, and especially
   **`buyUrl`** (your Gumroad / Payhip / Stripe / Kindle link, where payment happens).
2. Put in your real topics and sample words.
3. On GitHub: **Settings → Pages → Deploy from branch → `main` / root**.
   The site goes live at `https://<username>.github.io/VAG.github.io/`.

## Files
- `config.js`: all your book info (the only file you need to edit)
- `index.html` / `style.css`: the sales page
- `agent.js`: the sales assistant's brain
