// Text for the Help page.

export const apiKeySteps = [
  {
    title: 'Create an API key on your exchange',
    text: 'Log in to your exchange, open API Management and create a new key. Turn on read and trade permissions for USDT perpetual futures.',
  },
  {
    title: 'Keep withdrawals turned off',
    text: 'Do not enable Withdrawals or Transfers on the key. SM7X only needs permission to read your account and place trades.',
  },
  {
    title: 'Paste the key into SM7X',
    text: 'Open Exchanges, choose your exchange, then paste the API key and secret and connect. WEEX keys also need their passphrase.',
  },
]

// What the bot does, in plain words. Keep in step with the worker settings in deploy/compose.yml.
export const strategies = [
  {
    name: 'Price-gap strategy',
    tag: 'Main',
    summary:
      'Watches the most traded USDT perpetuals and compares each futures price with the spot price. When futures move unusually far from spot, the bot enters with a limit order and aims for the gap to close.',
    points: [
      'Take profit and stop loss on every trade',
      'A trailing exit locks in profit once the trade moves in its favour',
      'Closes after 2 hours if neither level is reached',
      'Up to 2 positions at a time',
    ],
  },
  {
    name: 'Trend 4h strategy',
    tag: 'Trend 4h',
    summary:
      'Follows the bigger trend on the top 30 coins using 4-hour candles. It enters when the trend turns, and only in the direction of the longer-term average.',
    points: [
      'Books half the position at +1%',
      'Moves the rest to breakeven once the trade is up by its risk',
      'From 60 minutes after the half, closes the rest once it is in profit after fees',
      'Exits early if the trend reverses',
      'Up to 4 positions, separate from the main strategy',
    ],
  },
]

export const protections = [
  { title: 'Stop loss on the exchange', text: 'Every position has its stop placed on the exchange, so it works even if SM7X is unreachable.' },
  { title: 'Sized by risk', text: 'Position size is set so a stop loss costs only a small, fixed share of your equity.' },
  { title: 'Pause after a loss', text: 'After a stop loss, the bot leaves that coin alone for 2 hours.' },
  { title: 'Liquid coins only', text: 'Coins with too little trading volume for the position size are skipped.' },
]

export const faqCategories = [
  { id: 'start', label: 'Getting started' },
  { id: 'safety', label: 'Safety & keys' },
  { id: 'trading', label: 'How the bot trades' },
  { id: 'results', label: 'Trades & profit' },
  { id: 'account', label: 'Plan & alerts' },
]

export const faqs = [
  // Getting started
  {
    category: 'start',
    question: 'How much capital do I need to start?',
    answer:
      'The bot can trade small amounts, but starting with at least $100 is recommended so orders meet exchange minimum sizes.',
  },
  {
    category: 'start',
    question: 'Which exchanges are supported?',
    answer:
      'Bybit, WEEX and BingX, trading USDT perpetual futures. You connect one exchange to your SM7X account at a time.',
  },
  {
    category: 'start',
    question: 'How do I start or stop the bot?',
    answer:
      'Open the Bot page and press Start. To stop, you can either stop new trades and let open positions finish by their own exits, or stop and close all open positions straight away.',
  },
  {
    category: 'start',
    question: 'Do I need to keep my computer or this page open?',
    answer:
      'No. The bot runs on SM7X servers around the clock. You can close the browser and check back any time.',
  },

  // Safety & keys
  {
    category: 'safety',
    question: 'Is my money safe? Do you have access to my funds?',
    answer:
      'SM7X is non-custodial. Your money stays on your exchange. A key with withdrawals turned off can place trades but cannot move funds out of your account.',
  },
  {
    category: 'safety',
    question: 'Which permissions should the API key have?',
    answer:
      'Read and trade permissions for USDT perpetual futures. Never turn on Withdrawals or Transfers for a bot key. SM7X does not need them.',
  },
  {
    category: 'safety',
    question: 'How is my API key stored?',
    answer:
      'The secret is encrypted before it is saved and is never shown again in SM7X. Only the last few characters of the key appear on screen so you can recognise it.',
  },
  {
    category: 'safety',
    question: 'How do I change or remove my key?',
    answer:
      'Stop the bot and wait for its open positions to close, then press Disconnect on the Exchanges or Overview page. You can connect a new key straight after. Disconnecting is blocked while positions are open, so they are never left without the bot watching them.',
  },

  // How the bot trades
  {
    category: 'trading',
    question: 'Why are all my positions in the same direction?',
    answer:
      'The Trend 4h strategy only trades with the bigger trend. When most coins are below their long-term average it opens shorts only, and when they are above it opens longs only. This is by design, not a fault.',
  },
  {
    category: 'trading',
    question: 'Why has the bot not opened a trade for a while?',
    answer:
      'It only trades when its conditions are met. Common reasons it waits: no price gap large enough to cover fees, the coin was paused after a recent stop loss, the coin has too little volume, or the position slots are already full.',
  },
  {
    category: 'trading',
    question: 'What leverage does the bot use?',
    answer:
      'Positions open at 15x. Your risk is set by the position size and the stop loss, not by the leverage, so a stop costs only a small share of equity. The Bot page shows the estimated risk of each open position.',
  },
  {
    category: 'trading',
    question: 'Can I close a position myself on the exchange?',
    answer:
      'Yes. The bot notices the position is gone and records it as closed on the exchange. Please do not edit or cancel the stop orders the bot placed while it is still managing the position.',
  },

  // Trades & profit
  {
    category: 'results',
    question: 'What does Net P&L include?',
    answer:
      'The profit or loss after trading fees and funding payments. While the exchange is still confirming the fills, the trade shows as pending and the totals include only known results.',
  },
  {
    category: 'results',
    question: 'What is Unr. PnL?',
    answer:
      'Unrealised profit or loss: what an open position would make or lose at the current price. It changes with the market until the position closes.',
  },
  {
    category: 'results',
    question: 'Why does one trade appear as First half and Second half?',
    answer:
      'Trend trades book half the position at +1%. Each half is listed as its own closed row, on the day it was booked.',
  },
  {
    category: 'results',
    question: 'When does "today" start?',
    answer:
      'At 00:00 UTC. All times and daily figures on SM7X use UTC, wherever you are.',
  },

  // Plan & alerts
  {
    category: 'account',
    question: 'How do I get trade alerts on Telegram?',
    answer:
      'Open the Bot page and link Telegram. You will get a message when a trade opens or closes, and a daily summary.',
  },
  {
    category: 'account',
    question: 'What happens when my plan ends?',
    answer:
      'The bot stops and closes its open positions. Choose a plan on the Exchanges page to start trading again.',
  },
]
