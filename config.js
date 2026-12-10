// =====================================================================
//  EDIT THIS FILE ONLY — everything on the site and in the sales agent
//  reads from here. Replace the placeholder values with your real ones.
// =====================================================================
window.BOOK = {
  title: "500 Essential French Words",          // your book's title
  author: "Your Name",                           // your name / brand
  price: "$9.99",                                // the price shown everywhere
  oldPrice: "",                                  // e.g. "$19.99" to show a discount, or "" for none
  buyUrl: "https://your-store-link.com",         // Gumroad / Payhip / Stripe / Amazon Kindle link
  bookWebsite: "",                               // your existing book website, or "" to hide
  wordCount: 500,
  formats: "PDF (works on phone, tablet, computer and e-readers)",
  delivery: "Instant download right after payment",
  refundPolicy: "",                              // e.g. "30-day money-back guarantee", or "" to hide
  hasAudio: false,                               // true if the book includes audio pronunciation
  contactEmail: "",                              // optional, shown for questions the agent can't answer

  // Topics covered in the book (shown on the page and used by the agent)
  topics: [
    "Greetings & introductions",
    "Numbers, days & time",
    "Food & restaurants",
    "Travel & directions",
    "Family & people",
    "Home & everyday objects",
    "Shopping & money",
    "The 100 most common verbs",
  ],

  // A free sample of words from the book (used in the preview and the quiz)
  sample: [
    { fr: "bonjour", en: "hello" },
    { fr: "merci", en: "thank you" },
    { fr: "la maison", en: "the house" },
    { fr: "manger", en: "to eat" },
    { fr: "le pain", en: "bread" },
    { fr: "la gare", en: "the train station" },
    { fr: "aujourd'hui", en: "today" },
    { fr: "l'ami", en: "the friend" },
    { fr: "acheter", en: "to buy" },
    { fr: "la voiture", en: "the car" },
    { fr: "l'eau", en: "water" },
    { fr: "demain", en: "tomorrow" },
  ],
};
