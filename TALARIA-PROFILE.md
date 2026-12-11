# Talaria seller profile: French with Ahmad

Paste each part into the matching box when you create your **seller** profile in Talaria.
Each part fits inside Talaria's character limit.

---

**Business name** (max 80)
```
French with Ahmad
```

**Business type** (max 80)
```
French vocabulary ebook for English-speaking beginners
```

**What you offer** (max 1000)
```
"French with Ahmad: 500 Words of French", a 46-page PDF ebook for beginners, $4.99, one-time payment. It teaches the 500 most useful everyday French words, each with its English meaning and a simple written pronunciation guide (for example: bonjour = bon-ZHOOR). Ten chapters: greetings and polite expressions, introducing yourself, family, numbers, days/months/time, food and drinks, at the restaurant, shopping, clothing, and home, plus practice sentences. Read it on a phone, tablet or computer, or print it. No audio. Good for travellers, students and anyone starting French from zero who wants to learn the basic words fast, about 10 minutes a day.
```

**Ideal customer** (max 500)
```
English speakers who are starting to learn French and are asking right now for help with it: beginners asking how to learn French vocabulary or which words to learn first, people travelling to France, Paris, Quebec or another French-speaking place soon who want basic phrases, students who need to build their French vocabulary, and people asking for a cheap, simple French book or PDF for beginners. Not teachers, not other sellers, not advanced learners.
```

**Location** (max 80)
```
Online, worldwide
```

**Website / link** (max 300). Hermes adds this to every message it drafts.
```
https://hillanusi.github.io/VAG.github.io/
```
This is the sales page where Camille closes the sale. It works once GitHub Pages is switched on (see the bottom of this file).
Until then, use `https://frenchwithahmad.com`.

---

## Settings in Talaria's `.env` for selling the book

```
TALARIA_SOURCES=web,reddit
TALARIA_MIN_SCORE=70
```

- **web** (needs `BRAVE_API_KEY`) and **reddit** (needs a free Reddit app at reddit.com/prefs/apps) are where French learners post questions.
- `hackernews` (tech people) and `maps` (local businesses) won't find book buyers, so they're left out.
- `internal` only finds buyers who signed up on Talaria. Add it back once Talaria has real users.
- `TALARIA_MIN_SCORE=70` keeps only people who are clearly asking for help right now.

## What Hermes should find (to check the leads make sense)

Good leads look like:
- "What's the best way to learn basic French vocabulary?"
- "Going to Paris in March, what French words should I know?"
- "Any good beginner French book or PDF?"
- "Just started learning French, struggling to remember words"

Rate these 👍 in Talaria. Rate 👎 for teachers advertising, people already fluent, or general news about France. Hermes learns from your ratings.

## Posting the replies

- Edit the draft so it sounds like you, and answer the person's question first. Mention the book as one helpful option.
- Read each subreddit's rules first. Many ban self-promotion links, so in those groups give a helpful answer without the link.
- A few good replies a day beats many copied ones.

## Switching on the sales page (one time)

1. On GitHub, merge the branch `claude/french-book-sales-agent-4qi4u1` into `main` in the `VAG.github.io` repository.
2. Go to **Settings → Pages → Deploy from branch → main / (root)** and save.
3. After a minute, the page is live at https://hillanusi.github.io/VAG.github.io/
