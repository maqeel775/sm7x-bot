// Text for the Help page.

export const apiKeySteps = [
  {
    title: 'Create an API key on your exchange',
    text: 'Log in to your exchange, open API Management and create a new key. Turn on Read-Write and Futures/Spot trading.',
  },
  {
    title: 'Keep withdrawals turned off',
    text: 'Do not enable Withdrawals or Transfers on the key. SM7X only needs permission to place trades.',
  },
  {
    title: 'Paste the key into SM7X',
    text: 'Open Exchanges, choose your exchange, then paste the API key and secret and connect.',
  },
]

export const faqs = [
  {
    question: 'Is my money safe? Do you have access to my funds?',
    answer:
      'SM7X is non-custodial. Your money stays on your exchange. A key with withdrawals turned off can place trades but cannot move funds out of your account.',
  },
  {
    question: 'How much capital do I need to start?',
    answer:
      'The bot can trade small amounts, but starting with at least $100 is recommended so orders meet exchange minimum sizes.',
  },
]
