// =====================================================================
//  EDIT THIS FILE ONLY. Everything on the site and in the sales
//  assistant (Camille) reads from here.
// =====================================================================
window.BOOK = {
  title: "French with Ahmad",
  subtitle: "500 Words of French",
  author: "Ahmad Hillany",
  price: "$4.99",
  oldPrice: "",                       // e.g. "$9.99" to show a discount, or "" for none
  wordCount: 500,
  pages: 46,
  chapters: 10,

  // How a sale closes: the customer emails Ahmad, Ahmad replies with a payment link,
  // and after payment the customer downloads the book.
  orderEmail: "Ahmad_hillany_321@hotmail.com",
  bookWebsite: "https://frenchwithahmad.com",
  // Optional second option for people who want to pay right away. Set to "" to hide it.
  instantBuyUrl: "https://frenchwithahmad.com/checkout.php",

  formats: "a PDF ebook you can read on your phone, tablet or computer, or print a personal copy",
  delivery: "Email Ahmad, he sends you a payment link, and once you've paid you download the PDF straight away",
  refundPolicy: "Refunds are reviewed individually. Just email Ahmad with your order details",
  hasAudio: false,                    // the book has written pronunciation guides, not audio

  topics: [
    "Greetings & polite expressions",
    "Introducing yourself",
    "Family & relationships",
    "Numbers",
    "Days, months, time & dates",
    "Food & drinks",
    "At the restaurant",
    "Shopping",
    "Clothing & accessories",
    "Home & furniture",
    "Bonus: practice sentences",
  ],

  // Real words from the book's sample pages (pages 3 and 23)
  sample: [
    { fr: "Bonjour", say: "bon-ZHOOR", en: "Hello" },
    { fr: "Bonsoir", say: "bon-SWAHR", en: "Good evening" },
    { fr: "Au revoir", say: "oh ruh-VWAHR", en: "Goodbye" },
    { fr: "À bientôt", say: "ah byan-TOH", en: "See you soon" },
    { fr: "Bonne nuit", say: "bun NWEE", en: "Good night" },
    { fr: "Merci beaucoup", say: "mer-SEE boh-KOO", en: "Thank you very much" },
    { fr: "De rien", say: "duh ree-AHN", en: "You're welcome" },
    { fr: "S'il vous plaît", say: "seel voo PLAH", en: "Please" },
    { fr: "Bienvenue", say: "byan-vuh-NEW", en: "Welcome" },
    { fr: "L'eau", say: "loh", en: "Water" },
    { fr: "Le pain", say: "luh PAN", en: "Bread" },
    { fr: "Le fromage", say: "luh fro-MAZH", en: "Cheese" },
    { fr: "Le poulet", say: "luh poo-LAY", en: "Chicken" },
    { fr: "Le beurre", say: "luh BUHR", en: "Butter" },
    { fr: "Le lait", say: "luh LAY", en: "Milk" },
    { fr: "L'œuf", say: "luhf", en: "Egg" },
  ],

  // Sample pages shown in the preview section
  previewPages: [
    { img: "images/sample-greetings.jpg", label: "Chapter 1: Greetings (page 3)" },
    { img: "images/sample-food.jpg", label: "Chapter 6: Food & drinks (page 23)" },
    { img: "images/sample-practice.jpg", label: "Practice sentences (page 43)" },
  ],
};
