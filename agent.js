// Fills the page from config.js and runs "Camille", the sales assistant.
// Camille answers buyer questions, handles objections, runs a free quiz,
// and always guides the visitor to the buy button.
(function () {
  const B = window.BOOK;
  const $ = (s) => document.querySelector(s);

  // ---------- Fill the page ----------
  document.querySelectorAll("[data-book]").forEach((el) => {
    el.textContent = B[el.dataset.book] ?? "";
  });
  document.querySelectorAll(".buy-link").forEach((a) => (a.href = B.buyUrl));
  $("#topics").innerHTML = B.topics.map((t) => `<li>${esc(t)}</li>`).join("");
  $("#sample").innerHTML = B.sample.slice(0, 8)
    .map((w) => `<div class="word"><b>${esc(w.fr)}</b>${esc(w.en)}</div>`).join("");
  if (!B.refundPolicy) $(".refund-faq").remove();
  if (!B.oldPrice) $(".old-price").remove();
  if (B.bookWebsite) {
    const l = $(".site-link"); l.href = B.bookWebsite; l.textContent = B.bookWebsite;
  } else $(".website-line").remove();
  $("#year").textContent = new Date().getFullYear();
  document.title = `${B.title} — French Vocabulary Ebook`;

  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // ---------- Chat UI ----------
  const log = $("#agent-log"), chips = $("#agent-chips"), input = $("#agent-input");
  let started = false, quiz = null, buyPitches = 0;

  function open(skipGreet) {
    $("#agent").hidden = false; $("#agent-toggle").hidden = true;
    if (!started) { started = true; if (skipGreet !== true) greet(); }
    input.focus();
  }
  function close() { $("#agent").hidden = true; $("#agent-toggle").hidden = false; }

  function add(text, who, html) {
    const d = document.createElement("div");
    d.className = "msg " + who;
    if (html) d.innerHTML = html; else d.textContent = text;
    log.appendChild(d); log.scrollTop = log.scrollHeight;
  }
  function say(text, opts = {}) {
    const t = document.createElement("div");
    t.className = "msg bot typing"; t.textContent = "Camille is typing…";
    log.appendChild(t); log.scrollTop = log.scrollHeight;
    setTimeout(() => {
      t.remove();
      let html = esc(text);
      if (opts.buy) html += `<br><a class="btn" href="${esc(B.buyUrl)}" target="_blank" rel="noopener">Get it for ${esc(B.price)} →</a>`;
      add(null, "bot", html);
      setChips(opts.chips || defaultChips());
    }, Math.min(400 + text.length * 8, 1400));
  }
  function setChips(list) {
    chips.innerHTML = "";
    list.forEach((c) => {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = c;
      b.onclick = () => handle(c);
      chips.appendChild(b);
    });
  }
  const defaultChips = () => ["What's inside?", "Price", "Am I a beginner?", "Free quiz 🎯", "Buy now"];

  // ---------- Conversation ----------
  function greet() {
    say(`Bonjour! 👋 I'm Camille. I can tell you anything about "${B.title}", the ebook with the ${B.wordCount} French words you'll use most.\n\nAre you learning French for travel, work, school, or just for fun?`,
      { chips: ["Travel ✈️", "Work 💼", "School 📚", "Fun 😊"] });
  }

  const intents = [
    { k: /format|pdf|kindle|device|phone|ipad|tablet|print|\bread\b/, r: () => [`It comes as ${B.formats}. You can also print the pages if you like studying on paper.`] },
    { k: /travel|trip|vacation|holiday|visit|paris|france/, r: () => [`Perfect! The book covers what travellers actually need: greetings, food & restaurants, directions, transport, shopping and money. With ${B.wordCount} words you can handle cafés, hotels, trains and small talk.`, { buy: true }] },
    { k: /work|job|business|career|office/, r: () => [`Great reason! Knowing the core ${B.wordCount} words makes meetings, emails and small talk with French colleagues much easier, and it's the base everything else builds on.`, { buy: true }] },
    { k: /school|exam|class|study|student|test|delf/, r: () => [`Nice! Vocabulary is what most students lack. The words are grouped by topic, which makes revising for class and exams much faster. Learn 10 a day and you'll finish the whole book in under 2 months.`, { buy: true }] },
    { k: /fun|hobby|myself|interest|culture|movie|music/, r: () => [`Love it! Learning for fun is the best kind. With the ${B.wordCount} most useful words you'll start understanding songs, films and conversations surprisingly fast.`, { buy: true }] },
    { k: /inside|content|cover|topic|what.*(learn|get)|chapter|include/, r: () => [`Inside you'll find ${B.wordCount} essential words, organised by topic:\n• ${B.topics.join("\n• ")}\n\nEach word comes with its English meaning.${B.hasAudio ? " It also includes audio pronunciation." : ""}`, { buy: true }] },
    { k: /price|cost|how much|\$|€|euro|dollar|pay/, r: () => [`It's only ${B.price}${B.oldPrice ? ` (normally ${B.oldPrice})` : ""}. That's less than one French lesson, and you keep the book forever.`, { buy: true }] },
    { k: /expensive|too much|cheap|discount|coupon|promo|deal|afford/, r: () => [`I get it, budget matters. But think about it: ${B.price} for ${B.wordCount} words is about ${perWord()} per word, and a single tutoring hour usually costs more than the whole book. ${B.refundPolicy ? `Plus there's a ${B.refundPolicy}, so there's no risk.` : ""}`, { buy: true }] },
    { k: /beginner|level|start|zero|never|basic|advanced|intermediate/, r: () => [`It's made for beginners! You don't need any French to start. If you already know a little, it's a fast way to fill in gaps and make sure you know the most-used words.`, { buy: true }] },
    { k: /deliver|download|receive|get it|when|instant|email/, r: () => [`${B.delivery}. No waiting and no shipping, so you can start learning in the next 5 minutes.`, { buy: true }] },
    { k: /refund|guarantee|money back|return|not like/, r: () => B.refundPolicy ? [`Yes, there's a ${B.refundPolicy}. If it's not for you, you get your money back.`, { buy: true }] : [`For refund questions please contact the author${B.contactEmail ? ` at ${B.contactEmail}` : ""}. I can tell you this though: the free quiz shows exactly the kind of words you'll learn, so you can try before you buy!`, { chips: ["Free quiz 🎯", "Buy now"] }] },
    { k: /audio|pronoun|listen|sound|speak/, r: () => B.hasAudio ? [`Yes! It includes audio pronunciation so you'll learn to say every word correctly.`, { buy: true }] : [`The book focuses on vocabulary and meanings. Tip: as you learn each word, type it into a free tool like Google Translate or Forvo to hear it spoken. It works really well alongside the book.`] },
    { k: /how long|fast|quick|time|busy|minutes|day/, r: () => [`Just 10 minutes a day! Learn about 10 words daily and you'll know all ${B.wordCount} in about ${Math.ceil(B.wordCount / 10 / 7)} weeks. Because it's an ebook, you can study on your phone anywhere: on the bus, at lunch, before bed.`, { buy: true }] },
    { k: /app|duolingo|free|youtube|why (buy|this)|better|different/, r: () => [`Apps are fun, but they spread words over months of gamified lessons. This book gives you the ${B.wordCount} most useful words in one place, organised by topic, to study at your own pace and keep forever. Lots of learners use it alongside an app to speed things up.`, { buy: true }] },
    { k: /sample|example|preview|show.*word|\btry\b/, r: () => [`Here are some words from the book:\n${B.sample.slice(0, 6).map((w) => `• ${w.fr} = ${w.en}`).join("\n")}\n\nWant to test yourself?`, { chips: ["Free quiz 🎯", "Buy now", "What's inside?"] }] },
    { k: /author|who (made|wrote)|writer/, r: () => [`The book was written by ${B.author}.${B.bookWebsite ? ` You can find more at ${B.bookWebsite}.` : ""}`] },
    { k: /contact|human|email|help|support/, r: () => [B.contactEmail ? `You can reach the author at ${B.contactEmail}. Or ask me, I'm happy to help!` : `Ask me anything and I'll do my best to help!`] },
    { k: /^(hi|hello|hey|bonjour|salut|yo)\b/, r: () => [`Bonjour! 😊 What would you like to know about the book?`] },
    { k: /thank|merci|thx/, r: () => [`De rien! (= "you're welcome", your first word from the book 😉). Ready to start?`, { buy: true }] },
    { k: /^(no|nah|not now|later|maybe)/, r: () => [`No problem at all! Before you go, want to take the free 5-question quiz? It takes 30 seconds and shows you how much French you already know.`, { chips: ["Free quiz 🎯", "What's inside?", "Price"] }] },
    { k: /^(yes|yeah|sure|ok|okay|yep)/, r: () => [`Wonderful! 🎉 Click below to get "${B.title}". The download arrives instantly.`, { buy: true }] },
  ];

  function perWord() {
    const n = parseFloat(String(B.price).replace(/[^0-9.,]/g, "").replace(",", "."));
    if (!n) return "a tiny amount";
    const sym = String(B.price).replace(/[0-9.,\s]/g, "") || "$";
    return `${sym}${(n / B.wordCount).toFixed(3)}`;
  }

  function handle(raw) {
    const text = raw.trim();
    if (!text) return;
    add(text, "user");
    input.value = "";
    if (quiz) return answerQuiz(text);

    const t = text.toLowerCase();
    if (/quiz|test me|game/.test(t)) return startQuiz();
    if (/buy|purchase|order|get (it|the book)|i want/.test(t)) {
      buyPitches++;
      return say(`Excellent choice! 🎉 Click below to get "${B.title}" for ${B.price}. ${B.delivery}.\n\nBon courage with your French!`, { buy: true });
    }
    const hit = intents.find((i) => i.k.test(t));
    if (hit) { const [msg, opts] = hit.r(); return say(msg, opts); }

    say(`Good question! I'm not 100% sure about that one${B.contactEmail ? `, so you can ask the author at ${B.contactEmail}` : ""}. Here's what I can help with:`,
      { chips: defaultChips() });
  }

  // ---------- Mini quiz (a hook that ends with a pitch) ----------
  function startQuiz() {
    open(true);
    const words = [...B.sample].sort(() => Math.random() - 0.5).slice(0, 5);
    quiz = { words, i: 0, score: 0 };
    say(`Let's go! 🎯 5 quick questions. Pick the right meaning.`, { chips: [] });
    setTimeout(askQuiz, 900);
  }
  function askQuiz() {
    const w = quiz.words[quiz.i];
    const wrong = B.sample.filter((x) => x.en !== w.en).sort(() => Math.random() - 0.5).slice(0, 2).map((x) => x.en);
    const opts = [w.en, ...wrong].sort(() => Math.random() - 0.5);
    say(`${quiz.i + 1}/5: What does "${w.fr}" mean?`, { chips: opts });
  }
  function answerQuiz(text) {
    const w = quiz.words[quiz.i];
    const ok = text.toLowerCase().trim() === w.en.toLowerCase();
    if (ok) quiz.score++;
    const feedback = ok ? "✅ Correct!" : `❌ It means "${w.en}".`;
    quiz.i++;
    if (quiz.i < quiz.words.length) {
      say(feedback, { chips: [] }); setTimeout(askQuiz, 1000);
    } else {
      const s = quiz.score; quiz = null;
      const verdict = s === 5 ? "Wow, perfect score! 🏆 You've got a great memory. Imagine what you'll do with all"
        : s >= 3 ? "Nice work! 👏 You're off to a great start. Now imagine knowing all"
        : "Good effort! 💪 That's exactly why this book exists. Soon you'll know all";
      say(`${feedback}\n\nYou scored ${s}/5. ${verdict} ${B.wordCount} words!`, { buy: true });
    }
  }

  // ---------- Wiring ----------
  $("#agent-toggle").onclick = () => open();
  $("#agent-close").onclick = close;
  $("#agent-form").onsubmit = (e) => { e.preventDefault(); handle(input.value); };

  // Proactively greet visitors after 15 seconds on the page
  setTimeout(() => { if (!started) open(); }, 15000);

  window.Agent = { open, startQuiz };
})();
