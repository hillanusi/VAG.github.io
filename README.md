# French with Ahmad: Sales Site + Sales Assistant

A sales page for **French with Ahmad: 500 Words of French** ($4.99 PDF, 46 pages, 10 chapters),
with **Camille**, a built-in chat assistant who sells the book 24/7.

## How a sale works
1. A visitor chats with Camille. She answers questions, handles objections and runs a free quiz with real words from the book.
2. When they're ready, she opens an email to Ahmad that's already written ("I'd like to buy… please send me the payment link").
3. Ahmad replies with the payment link, and after paying the customer downloads the book.
4. Optional: an "or buy instantly on the website" link to frenchwithahmad.com/checkout.php (set `instantBuyUrl` to `""` in `config.js` to hide it).

## Editing
Everything (price, email, topics, sample words) is in **`config.js`**.

## Going live
GitHub: **Settings → Pages → Deploy from branch → `main` / root**.

# Coffee Shop POS

A separate till app in **`pos/`** (open `/pos/` on the site). It covers the menu, orders, open orders,
discounts, complimentary items, voids, receipts, reports and day close.

- Data is stored only in the browser of the device that runs it. Devices do not share data.
- Use **Settings → Download backup** regularly.
- The manager PIN discourages staff mistakes. It is not strong security: anyone with full access to the device can get past it.
