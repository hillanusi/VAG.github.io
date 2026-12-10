// Fills the page from config.js and runs "Camille", the sales assistant.
// Camille answers buyer questions, handles objections, runs a free quiz,
// and closes the sale: the customer emails Ahmad to get a payment link.
(function () {
  const B = window.BOOK;
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fullTitle = `${B.title}: ${B.subtitle}`;

  // ---------- The order email (how every sale closes) ----------
  function mailto() {
    const subject = `I'd like to buy "${fullTitle}" (${B.price})`;
    const body = `Hi Ahmad,\n\nI'd like to buy your ebook "${fullTitle}" for ${B.price}. Please send me the payment link.\n\nMy name: \n\nThank you!`;
    return `mailto:${B.orderEmail}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
  }
  function orderHtml() {
    let h = `<a class="btn" href="${esc(mailto())}">✉️ Email Ahmad to order (${esc(B.price)})</a>`;
    h += `<span class="alt">Email didn't open? Write to <b>${esc(B.orderEmail)}</b> <button class="copy" type="button" data-copy="${esc(B.orderEmail)}">copy</button></span>`;
    if (B.instantBuyUrl) h += `<span class="alt">Or <a href="${esc(B.instantBuyUrl)}" target="_blank" rel="noopener">buy instantly on the website</a></span>`;
    return h;
  }

  // ---------- Fill the page ----------
  document.querySelectorAll("[data-book]").forEach((el) => (el.textContent = B[el.dataset.book] ?? ""));
  if (!B.oldPrice) $(".old-price").remove();
  $("#topics").innerHTML = B.topics.map((t) => `<li>${esc(t)}</li>`).join("");
  $("#pages").innerHTML = B.previewPages
    .map((p) => `<figure data-img="${esc(p.img)}"><img src="${esc(p.img)}" alt="${esc(p.label)}" loading="lazy"><figcaption>${esc(p.label)}</figcaption></figure>`).join("");
  document.querySelectorAll("#pages figure").forEach((f) => (f.onclick = () => {
    $("#lightbox img").src = f.dataset.img; $("#lightbox").hidden = false;
  }));
  $("#sample").innerHTML = B.sample.slice(0, 8)
    .map((w) => `<div class="word"><b>${esc(w.fr)}</b><i>${esc(w.say)}</i>${esc(w.en)}</div>`).join("");
  const site = $(".site-link"); site.href = B.bookWebsite; site.textContent = B.bookWebsite.replace(/^https?:\/\//, "");
  const mail = $(".mail-link"); mail.href = `mailto:${B.orderEmail}`; mail.textContent = B.orderEmail;
  $("#year").textContent = new Date().getFullYear();

  // ---------- Chat UI ----------
  const log = $("#agent-log"), chips = $("#agent-chips"), input = $("#agent-input");
  let started = false, quiz = null;

  function open(skipGreet) {
    $("#agent").hidden = false; $("#agent-toggle").hidden = true;
    if (!started) { started = true; if (skipGreet !== true) greet(); }
    input.focus();
  }
  function close() { $("#agent").hidden = true; $("#agent-toggle").hidden = false; }

  function add(html, who) {
    const d = document.createElement("div");
    d.className = "msg " + who; d.innerHTML = html;
    log.appendChild(d); log.scrollTop = log.scrollHeight;
  }
  function say(text, opts = {}) {
    const t = document.createElement("div");
    t.className = "msg bot typing"; t.textContent = "Camille is typing…";
    log.appendChild(t); log.scrollTop = log.scrollHeight;
    setTimeout(() => {
      t.remove();
      add(esc(text) + (opts.buy ? "<br>" + orderHtml() : ""), "bot");
      setChips(opts.chips || defaultChips());
    }, Math.min(400 + text.length * 7, 1400));
  }
  function setChips(list) {
    chips.innerHTML = "";
    list.forEach((c) => {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = c; b.onclick = () => handle(c);
      chips.appendChild(b);
    });
  }
  const defaultChips = () => ["What's inside?", "Price", "Am I a beginner?", "How do I pay?", "Free quiz 🎯", "I want it!"];

  // Copy-email buttons inside chat messages
  log.addEventListener("click", (e) => {
    const b = e.target.closest("[data-copy]");
    if (!b) return;
    navigator.clipboard?.writeText(b.dataset.copy).then(() => (b.textContent = "copied ✓"));
  });

  // ---------- Conversation ----------
  function greet() {
    say(`Bonjour! 👋 I'm Camille. I can tell you all about "${fullTitle}", Ahmad's ebook with the ${B.wordCount} everyday French words you'll use most, each with its meaning and pronunciation.\n\nWhat are you learning French for?`,
      { chips: ["Travel ✈️", "Work 💼", "School 📚", "Fun 😊"] });
  }

  const intents = [
    { k: /format|pdf|kindle|device|phone|ipad|tablet|computer|print|\bread\b|physical|shipping|ship/, r: () => [`It's ${B.formats}. Nothing is shipped, so you can start reading the moment you have it.`] },
    { k: /pay|payment|paypal|card|crypto|usdc|wallet|bank|transfer/, r: () => [`It's easy: tap the button below and an email to Ahmad opens, already written. Just press send. Ahmad replies with your payment link, and as soon as you've paid you download the PDF.`, { buy: true }] },
    { k: /travel|trip|vacation|holiday|visit|paris|france|tourist/, r: () => [`Perfect! 🧳 The book has exactly what travellers need: greetings, numbers, food & drinks, a whole chapter for the restaurant, shopping and clothes. With the pronunciation guide (like "s'il vous plaît" = seel voo PLAH) you'll actually be understood.`, { buy: true }] },
    { k: /\bwork\b|job|business|career|office|colleague/, r: () => [`Great reason! Greetings, introductions, numbers, dates and times are the words you use every day with French-speaking colleagues and clients. The book gives you all of them, ready to use.`, { buy: true }] },
    { k: /school|exam|class|study|student|\btest\b|delf|university/, r: () => [`Nice! Vocabulary is what most students are missing. The ${B.chapters} chapters are organised by topic and there are practice sentences at the end, so revising is quick. Learn 10 words a day and you'll finish the book in 7 weeks.`, { buy: true }] },
    { k: /fun|hobby|myself|interest|culture|movie|music|love/, r: () => [`Love it! 💙 Learning for fun is the best kind. Start with "bonjour" (bon-ZHOOR) and in a few weeks you'll recognise words in songs, films and menus everywhere.`, { buy: true }] },
    { k: /inside|content|topic|what.*(learn|get)|chapter|include|cover/, r: () => [`Inside: ${B.pages} pages, ${B.wordCount} words and ${B.chapters} everyday chapters:\n• ${B.topics.join("\n• ")}\n\nEvery word has its English meaning and a written pronunciation guide.`, { buy: true }] },
    { k: /price|cost|how much|\$|€|euro|dollar/, r: () => [`It's only ${B.price}${B.oldPrice ? ` (normally ${B.oldPrice})` : ""}, a one-time payment with no subscription. That's less than a coffee and a croissant ☕🥐, and the book is yours to keep.`, { buy: true }] },
    { k: /expensive|too much|cheap|discount|coupon|promo|deal|afford/, r: () => [`I understand! But ${B.price} for ${B.wordCount} words is less than 1 cent per word 😄, and one French lesson usually costs 5 or 10 times more than the whole book.`, { buy: true }] },
    { k: /beginner|level|zero|never|basic|advanced|intermediate|know.*french/, r: () => [`Yes, it's made for beginners! You don't need any French to start. Every word comes with its English meaning and a simple pronunciation hint, like "merci beaucoup" = mer-SEE boh-KOO.`, { buy: true }] },
    { k: /deliver|download|receive|get it|when|instant|after/, r: () => [`${B.delivery}. No waiting and no shipping.`, { buy: true }] },
    { k: /refund|guarantee|money back|return|not like/, r: () => [`${B.refundPolicy}. And you can see real pages from the book on this site before buying, so you know exactly what you're getting.`, { chips: ["Free quiz 🎯", "I want it!", "What's inside?"] }] },
    { k: /audio|pronoun|listen|sound|speak|say/, r: () => [B.hasAudio ? `Yes! It includes audio pronunciation.` : `Every word has a written pronunciation guide, for example:\n• Bonjour = bon-ZHOOR\n• De rien = duh ree-AHN\n• Le fromage = luh fro-MAZH\nThere are no audio recordings, but the guides make it easy to say every word out loud.`, { buy: true }] },
    { k: /how long|fast|quick|time|busy|minutes|daily/, r: () => [`Just 10 minutes a day! A page and a coffee ☕. Learn about 10 words a day and you'll know all ${B.wordCount} in about ${Math.ceil(B.wordCount / 10 / 7)} weeks. It's a PDF, so you can study on your phone anywhere.`, { buy: true }] },
    { k: /app|duolingo|free|youtube|why (buy|this)|better|different/, r: () => [`Apps spread words out over months of games. This book puts the ${B.wordCount} most useful words in one calm, easy-to-browse place, sorted by topic, with pronunciation, and it's yours forever. Lots of people use it alongside an app to go faster.`, { buy: true }] },
    { k: /sample|example|preview|show.*word|\btry\b|page/, r: () => [`Here are a few words from the book:\n${B.sample.slice(0, 6).map((w) => `• ${w.fr} (${w.say}) = ${w.en}`).join("\n")}\n\nYou can also see 3 real pages on this site. Want to test yourself?`, { chips: ["Free quiz 🎯", "I want it!", "What's inside?"] }] },
    { k: /author|ahmad|who (made|wrote)|writer/, r: () => [`The book was written by ${B.author}, who made it as a calm, easy place to start learning French. His advice: "You don't have to sound perfect to say bonjour. Start small. Keep going."`, { buy: true }] },
    { k: /contact|human|email|help|support|question/, r: () => [`You can email Ahmad directly at ${B.orderEmail}. Or ask me, I'm happy to help!`] },
    { k: /^(hi|hello|hey|bonjour|salut|yo)\b/, r: () => [`Bonjour! 😊 What would you like to know about the book?`] },
    { k: /thank|merci|thx/, r: () => [`De rien! (duh ree-AHN = "you're welcome", page 3 of the book 😉) Ready to start?`, { buy: true }] },
    { k: /^(no|nah|not now|later|maybe)/, r: () => [`No problem at all! Before you go, want to try the free 5-question quiz? It takes 30 seconds and shows how much French you already know.`, { chips: ["Free quiz 🎯", "What's inside?", "Price"] }] },
    { k: /^(yes|yeah|sure|ok|okay|yep|oui)/, r: () => closeDeal() },
  ];

  function closeDeal() {
    return [`Excellent choice! 🎉 Here's how to get it:\n1. Tap the button below. An email to Ahmad opens, already written.\n2. Press send. Ahmad replies with your payment link.\n3. Pay ${B.price} and download your book.\n\nBon courage with your French! 🇫🇷`, { buy: true, chips: ["How do I pay?", "What's inside?"] }];
  }

  function handle(raw) {
    const text = raw.trim();
    if (!text) return;
    add(esc(text), "user");
    input.value = "";
    if (quiz) return answerQuiz(text);
    const t = text.toLowerCase();
    if (/quiz|test me|game/.test(t)) return startQuiz(true);
    if (/buy|purchase|order|i want|get (it|the book|one)|sign me up|take it/.test(t)) return say(...closeDeal());
    const hit = intents.find((i) => i.k.test(t));
    if (hit) return say(...hit.r());
    say(`Good question! I'm not sure about that one, but Ahmad can answer you at ${B.orderEmail}. Here's what I can help with:`);
  }

  // ---------- Mini quiz (a hook that ends with a pitch) ----------
  function startQuiz(fromChat) {
    open(true);
    const words = [...B.sample].sort(() => Math.random() - 0.5).slice(0, 5);
    quiz = { words, i: 0, score: 0 };
    say(`${fromChat === true ? "" : "Bonjour! "}Let's go! 🎯 5 quick questions, using real words from the book. Pick the right meaning.`, { chips: [] });
    setTimeout(askQuiz, 1100);
  }
  function askQuiz() {
    const w = quiz.words[quiz.i];
    const wrong = B.sample.filter((x) => x.en !== w.en).sort(() => Math.random() - 0.5).slice(0, 2).map((x) => x.en);
    say(`${quiz.i + 1}/5: What does "${w.fr}" (${w.say}) mean?`, { chips: [w.en, ...wrong].sort(() => Math.random() - 0.5) });
  }
  function answerQuiz(text) {
    const w = quiz.words[quiz.i];
    const ok = text.toLowerCase() === w.en.toLowerCase();
    if (ok) quiz.score++;
    const feedback = ok ? "✅ Correct!" : `❌ It means "${w.en}".`;
    quiz.i++;
    if (quiz.i < quiz.words.length) { say(feedback, { chips: [] }); return setTimeout(askQuiz, 1100); }
    const s = quiz.score; quiz = null;
    const verdict = s === 5 ? "Parfait! 🏆 Perfect score. Imagine what you'll do with all"
      : s >= 3 ? "Très bien! 👏 You're off to a great start. Now imagine knowing all"
      : "Good effort! 💪 That's exactly why this book exists. Soon you'll know all";
    say(`${feedback}\n\nYou scored ${s}/5. ${verdict} ${B.wordCount} words!`, { buy: true });
  }

  // ---------- Wiring ----------
  $("#agent-toggle").onclick = () => open();
  $("#agent-close").onclick = close;
  $("#agent-form").onsubmit = (e) => { e.preventDefault(); handle(input.value); };
  setTimeout(() => { if (!started) open(); }, 15000);   // greet visitors after 15 seconds

  window.Agent = {
    open,
    startQuiz,
    order() { open(true); say(...closeDeal()); },
  };
})();
