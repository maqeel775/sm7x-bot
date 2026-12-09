// Text for the Help page. Written for everyday users: plain words, no trading jargon,
// and nothing about how the bot decides its trades.

export const apiKeySteps = [
  {
    title: 'Create an API key on your exchange',
    text: 'Log in to your exchange, open API Management and create a new key. Allow it to read your account and to trade futures.',
  },
  {
    title: 'Keep withdrawals turned off',
    text: 'Do not allow Withdrawals or Transfers on the key. SM7X only needs to see your account and place trades.',
  },
  {
    title: 'Paste the key into SM7X',
    text: 'Open Exchanges, choose your exchange, then paste the API key and secret and connect. WEEX keys also need their passphrase.',
  },
]

export const faqCategories = [
  { id: 'start', label: 'Getting started' },
  { id: 'safety', label: 'Safety & keys' },
  { id: 'using', label: 'Using the bot' },
  { id: 'results', label: 'Trades & profit' },
  { id: 'account', label: 'Plan & alerts' },
]

export const faqs = [
  // Getting started
  {
    category: 'start',
    question: 'How much money do I need to start?',
    answer: 'We recommend at least $100, so every trade is large enough for your exchange to accept it.',
  },
  {
    category: 'start',
    question: 'Which exchanges can I use?',
    answer: 'Bybit, WEEX and BingX. You can connect one exchange to your SM7X account at a time.',
  },
  {
    category: 'start',
    question: 'How do I start or stop the bot?',
    answer:
      'Open the Bot page and press Start. When you stop it, you can either let the open trades finish on their own, or close them all straight away.',
  },
  {
    category: 'start',
    question: 'Do I need to keep my computer or this page open?',
    answer: 'No. The bot runs on our servers day and night. You can close the browser and check back any time.',
  },

  // Safety & keys
  {
    category: 'safety',
    question: 'Is my money safe? Can you take my funds?',
    answer:
      'Your money always stays in your own exchange account. Because withdrawals are turned off on your key, SM7X can place trades but can never move money out.',
  },
  {
    category: 'safety',
    question: 'Which options should I turn on for the API key?',
    answer: 'Only reading your account and trading futures. Never turn on Withdrawals or Transfers.',
  },
  {
    category: 'safety',
    question: 'Is my API key kept private?',
    answer:
      'Yes. Your key is stored in a locked (encrypted) form and the secret is never shown again. You will only see the last few characters, so you can recognise it.',
  },
  {
    category: 'safety',
    question: 'How do I change or remove my key?',
    answer:
      'Stop the bot and wait for its open trades to finish, then press Disconnect on the Exchanges page. You can connect a new key straight after.',
  },

  // Using the bot
  {
    category: 'using',
    question: 'Why has the bot not opened a trade for a while?',
    answer:
      'The bot only trades when it finds a good chance. On quiet days it may wait for hours. This is normal and helps protect your money.',
  },
  {
    category: 'using',
    question: 'Why are all my trades in the same direction?',
    answer:
      'The bot follows the market. When most prices are moving the same way, its trades often point the same way too. This is expected.',
  },
  {
    category: 'using',
    question: 'Does every trade have a loss limit?',
    answer:
      'Yes. Every trade is opened with a loss limit already set on your exchange, so a single trade can only lose a small, planned amount.',
  },
  {
    category: 'using',
    question: 'Can I close a trade myself?',
    answer:
      'Yes, you can close it on your exchange and the bot will notice. Please do not change or cancel the orders the bot placed while a trade is still open.',
  },

  // Trades & profit
  {
    category: 'results',
    question: 'What does Net P&L mean?',
    answer: 'Your profit or loss after the exchange has taken its fees. It is the amount that actually changed in your account.',
  },
  {
    category: 'results',
    question: 'What does Unr. PnL mean?',
    answer: 'The profit or loss of a trade that is still open. It moves with the price and becomes final when the trade closes.',
  },
  {
    category: 'results',
    question: 'Why does one trade show as First part and Second part?',
    answer: 'Sometimes the bot takes part of the profit early and closes the rest later. Each part is listed as its own row.',
  },
  {
    category: 'results',
    question: 'When does "today" start?',
    answer: 'At 00:00 UTC. All times and daily numbers on SM7X use UTC, wherever you live.',
  },

  // Plan & alerts
  {
    category: 'account',
    question: 'Can I get alerts on my phone?',
    answer: 'Yes. Open the Bot page and connect Telegram. You will get a message when a trade opens or closes, plus a daily summary.',
  },
  {
    category: 'account',
    question: 'How do I choose a plan?',
    answer: 'Connect your exchange first. The bot reads your futures balance and shows the plan for it. Every plan needs at least $1,000. Your first week is free. After that, choose a plan length on the Exchanges page and activate it.',
  },
  {
    category: 'account',
    question: 'What if my balance grows above my plan?',
    answer: 'The bot keeps trading, but only with up to your plan\'s balance limit. When your plan ends, choose a bigger plan to trade with your full balance.',
  },
  {
    category: 'account',
    question: 'What happens when my plan ends?',
    answer: 'The bot stops and closes its open trades. To renew, choose a plan on the Exchanges page and activate it, then start the bot on the Bot page.',
  },
]
