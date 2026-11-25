import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.bot.strategy import Candle, Signal, trend_confirmed
from app.config import settings
from app.exchanges import ExchangeError

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
RULES = {'T': dict(max_leverage=5, max_market_qty=1000, qty_step=.001, min_qty=.001, min_notional=5, tick=.01)}


def candles(closes):
    return [Candle(i*900_000, c, c, c, c, 1) for i, c in enumerate(closes)]


class TrendConfirmTests(unittest.TestCase):
    def test_agrees_only_with_the_trend_side(self):
        rising = candles([100 + i*.1 for i in range(60)])
        falling = candles([100 - i*.1 for i in range(60)])
        self.assertTrue(trend_confirmed('Buy', rising))
        self.assertFalse(trend_confirmed('Sell', rising))
        self.assertTrue(trend_confirmed('Sell', falling))
        self.assertFalse(trend_confirmed('Buy', falling))

    def test_missing_data_never_confirms(self):
        self.assertFalse(trend_confirmed('Buy', candles([100]*5)))
        self.assertFalse(trend_confirmed('Buy', []))


class LimitEntryEngineTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.taker_fee_rate.return_value = .00055
        self.client.entry_quote.return_value = {'bid': 99.9, 'ask': 100.1}
        self.client.open_limit.return_value = 'limit-order'
        self.client.open_positions.return_value = []
        self.client.entry_executions.return_value = []
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp())
        self.engine.instrument_rules = RULES
        self.engine.tg.opened_text.return_value = 'SM7X opened LONG T'
        self.bot = SimpleNamespace(user_id=1, status='running')
        self.patches = [patch.object(settings, 'bot_exit_policy', 'risk_reward_v1'),
                        patch.object(settings, 'bot_entry_order', 'limit'),
                        patch.object(settings, 'bot_candle_minutes', 3),
                        patch('app.exchanges.bybit._site', return_value='testnet')]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def place(self, side='Buy'):
        signal = Signal('T', side, 100, .5, 55, 95, 10000, 0,
                        99 if side == 'Buy' else 101, 110 if side == 'Buy' else 90)
        return self.engine.open_one(Mock(), self.bot, SimpleNamespace(exchange_name='bybit'), '', '', signal, 250, 2.5)

    def later(self, minutes):
        self.engine.clock = lambda: (NOW + timedelta(minutes=minutes)).timestamp()

    def test_candle_failure_skips_only_affected_pair(self):
        self.engine.universe = [{"symbol": s, "turnover": 100} for s in ("A", "B", "C")]
        self.client.quote_maps.return_value = (
            {s: (100, 101) for s in "ABC"}, {s: (103, 104) for s in "ABC"})
        bars = [[i, 103, 104, 102, 103, 10] for i in range(30)]
        self.client.candles.side_effect = [bars, ExchangeError("unavailable"), bars]
        db = Mock()
        with patch.object(settings, "bot_strategy", "perp_spot_reference"), patch.object(self.engine, "refresh_market"):
            signals = self.engine.scan(db, 29)
        self.assertEqual([s.symbol for s in signals], ["A", "C"])
        self.assertIn("B", db.add.call_args.args[0].data["candle_errors"])

    def test_bingx_skips_unreliable_references_before_signal_creation(self):
        self.engine.venue_name = "BingX"
        self.engine.universe = [dict(symbol=s, turnover=100) for s in ("ACE", "WIDE", "GOOD")]
        self.client.quote_maps.return_value = (
            {"ACE": (.0266, .028), "WIDE": (99, 101), "GOOD": (100, 100.1)},
            {"ACE": (.071, .072), "WIDE": (102, 102.1), "GOOD": (101, 101.1)})
        self.client.candles.return_value = [[i, 101, 102, 100, 101, 10] for i in range(30)]
        db = Mock()
        with patch.object(settings, "bot_strategy", "perp_spot_reference"), patch.object(self.engine, "refresh_market"):
            signals = self.engine.scan(db, 29)
        self.assertEqual([s.symbol for s in signals], ["GOOD"])
        self.assertEqual([row["reason"] for row in db.add.call_args.args[0].data["skipped_candidates"]],
                         ["reference_price_divergence", "wide_reference_spread"])
        self.client.candles.assert_called_once()

    def test_slot_message_distinguishes_pending_from_open(self):
        db = Mock()
        db.scalars.return_value.all.return_value = [SimpleNamespace(status=s) for s in ("open", "pending")]
        with patch.object(self.engine, "keys", return_value=(None, "", "")), patch.object(settings, "bot_max_positions", 2):
            self.engine.open_trades(db, self.bot, [Signal("X", "Buy", 100, .5, 55, 95, 10000, 0)])
        self.assertEqual(db.add.call_args.args[0].data["reason"], "slots_full")
        self.assertIn("open: 1, pending: 1, closing: 0", db.add.call_args.args[0].message)
        self.client.open_limit.assert_not_called()

    def test_places_resting_limit_at_signal_close_without_trailing_yet(self):
        trade = self.place()
        self.assertEqual(trade.status, 'pending')
        args = self.client.open_limit.call_args.args
        self.assertEqual(args[3], 'Buy')
        self.assertEqual(args[5], '100.00')  # limit price = signal close
        self.client.open_market.assert_not_called()
        self.client.set_trailing_stop.assert_not_called()
        self.assertEqual(trade.signal['entry_order']['expires_at'], (NOW + timedelta(minutes=3)).isoformat())

    def test_bingx_caps_both_sides_and_uses_resting_prices(self):
        self.engine.venue_name = "BingX"
        self.client.leverage_limit.return_value = 5
        self.client.entry_capacity.return_value = (10, 100)
        self.client.entry_quote.return_value = dict(bid=99.9, ask=100.1, exchange_ms=self.engine.now_ms())
        for side, price in (("Buy", "99.90"), ("Sell", "100.10")):
            trade = self.place(side)
            self.assertEqual(self.client.open_limit.call_args.args[5], price)
            self.assertLessEqual(trade.qty * trade.entry_price, 100)
            self.assertGreater(trade.qty * trade.entry_price, 99)
        self.client.open_limit.side_effect = ExchangeError("Would take liquidity", code=101215)
        self.assertIsNone(self.place())
        self.client.open_market.assert_not_called()
        self.client.entry_quote.return_value["exchange_ms"] -= 10000
        self.client.open_limit.reset_mock()
        self.assertIsNone(self.place())
        self.client.open_limit.assert_not_called()

    def test_bingx_demo_depth_blocks_or_reduces_before_submission(self):
        self.engine.venue_name = "BingX"
        self.client._site.return_value = "demo trading"
        self.client.leverage_limit.return_value = 5
        self.client.entry_capacity.return_value = (10, 100)
        top = dict(bid=99.9, ask=100.1, exchange_ms=self.engine.now_ms())
        self.client.entry_quote.return_value = dict(top, depth={
            "mark": dict(price=100, observed_ms=self.engine.now_ms()),
            "bids": [[99.9, .001]], "asks": [[100.1, 1]]})
        self.assertIsNone(self.place())
        self.client.open_limit.assert_not_called()
        self.client.entry_quote.assert_called_once_with("T", with_depth=True)
        self.client.entry_quote.side_effect = ExchangeError("depth unavailable")
        self.assertIsNone(self.place())
        self.client.open_limit.assert_not_called()
        self.client.entry_quote.side_effect = None
        self.client.entry_quote.return_value["depth"]["bids"] = [[99.9, .55]]
        self.client.entry_quote.return_value["depth"]["mark"]["price"] = 99.9
        trade = self.place()
        depth = trade.signal["paper_entry"]["exit_depth"]
        self.assertEqual(depth["action"], "reduce")
        self.assertEqual(trade.qty, depth["paper_qty"])
        self.assertEqual(float(self.client.open_limit.call_args.args[4]), trade.qty)
        self.assertAlmostEqual(trade.margin, trade.qty * trade.entry_price / trade.leverage)

    def test_half_r_trail_is_scoped_to_new_bingx_demo_entries(self):
        self.client.leverage_limit.return_value = 5
        self.client.entry_capacity.return_value = (1000, 100000)
        self.client.entry_quote.return_value = dict(bid=100, ask=100.01, exchange_ms=self.engine.now_ms(),
            depth={"mark": dict(price=100, observed_ms=self.engine.now_ms()), "bids": [[100, 1000]],
                   "asks": [[100.01, 1000]]})
        with patch.object(settings, "bot_exit_policy", "risk_reward_v2"), patch.object(self.engine, "site", return_value="demo trading"), patch(
                "app.bot.engine.exit_depth.decision", return_value={"action": "keep"}) as gate:
            for venue in ("Bybit", "WEEX", "BingX"):
                self.engine.venue_name = venue
                for side in ("Buy", "Sell"):
                    trade = self.place(side)
                    policy = trade.signal["exit_policy"]
                    self.assertEqual(policy["activation_risk"], .5 if venue == "BingX" else 0.)
                    if venue != "BingX":
                        self.assertNotIn("comparison_activation_risk", policy)
                        continue
                    self.assertEqual(gate.call_args.args[5]["activation_risk"], .5)  # the real first exit
                    self.assertGreater((1 if side == "Buy" else -1) * (trade.signal["paper_entry"]["first_trigger"] - trade.entry_price), 0)
                    config = self.engine.add_trailing_stop(Mock(), self.bot, "", "", trade, RULES["T"])
                    trade.signal = {**trade.signal, "trailing": config}
                    earlier = config["comparison"]["active_price"]
                    sign = 1 if side == "Buy" else -1
                    self.assertGreater(sign * (config["active_price"] - earlier), 0)
                    self.assertFalse(self.engine.worker_trail(trade, earlier))
                    retracement = earlier - sign * (config["distance"] + .01)
                    self.assertFalse(self.engine.worker_trail(trade, retracement))
                    self.assertEqual(trade.signal["trailing"]["comparison"]["exit_mark"], retracement)
                    self.assertFalse(self.engine.worker_trail(trade, config["active_price"]))
                    self.assertTrue(self.engine.worker_trail(trade, config["active_price"] - sign * (config["distance"] + .01)))

    def test_bingx_demo_sizes_order_against_half_budget(self):
        self.engine.venue_name = "BingX"
        self.client._site.return_value = "demo trading"
        self.client.leverage_limit.return_value = 5
        self.client.entry_capacity.return_value = (1000, 100000)
        self.client.entry_quote.return_value = dict(bid=99.99, ask=100.01, exchange_ms=self.engine.now_ms(),
            depth={"mark": dict(price=99.99, observed_ms=self.engine.now_ms()), "bids": [[99.99, 1000]]})
        with patch.object(settings, "bot_sizing_mode", "risk"):
            trade = self.place()
        risk = trade.signal["risk"]
        self.assertEqual(risk["budget_usdt"], 1.25)
        self.assertLessEqual(risk["planned_loss_usdt"], 1.25)
        self.assertEqual(float(self.client.open_limit.call_args.args[4]), risk["planned_qty"])

    def test_quote_observes_without_repricing_or_blocking(self):
        trade = self.place()
        self.assertEqual(trade.signal['entry_order']['quote']['bid'], 99.9)
        self.assertEqual(self.client.open_limit.call_args.args[5], '100.00')
        self.client.entry_quote.side_effect = ExchangeError('quote timed out')
        trade = self.place()
        self.assertEqual(trade.signal['entry_order']['quote'], {'error': 'quote timed out'})
        self.assertEqual(trade.status, 'pending')

    def test_limit_entries_are_rejected_on_mainnet(self):
        with patch('app.exchanges.bybit._site', return_value='main site'), \
             patch.object(settings, 'bot_exit_policy', 'legacy'):
            with self.assertRaises(ExchangeError):
                self.place()
        self.client.open_limit.assert_not_called()

    def test_waits_while_resting_before_deadline(self):
        trade = self.place()
        self.client.order_state.return_value = dict(status='New', filled_qty=0, avg_price=0)
        self.later(1)
        db = Mock()
        self.engine.manage_pending(db, self.bot, '', '', trade)
        self.assertEqual(trade.status, 'pending')
        self.client.cancel_order.assert_not_called()
        db.delete.assert_not_called()

    def test_unfilled_order_is_cancelled_at_deadline_and_removed(self):
        trade = self.place()
        self.client.order_state.side_effect = [dict(status='New', filled_qty=0, avg_price=0),
                                               dict(status='Cancelled', filled_qty=0, avg_price=0)]
        self.later(3)
        db = Mock()
        self.engine.manage_pending(db, self.bot, '', '', trade)
        self.client.cancel_order.assert_called_once()
        db.delete.assert_called_once_with(trade)
        self.engine.tg.send.assert_not_called()

    def test_postonly_rejection_releases_slot_without_open_alert(self):
        trade = self.place()
        self.client.order_state.return_value = dict(status='Cancelled', filled_qty=0, avg_price=0,
                                                    reject_reason='EC_PostOnlyWillTakeLiquidity')
        db = Mock()
        self.engine.manage_pending(db, self.bot, '', '', trade)
        event = db.add.call_args.args[0]
        self.assertEqual(event.data["reason"], "EC_PostOnlyWillTakeLiquidity")
        self.assertEqual(event.data["entry_order"]["quote"]["bid"], 99.9)
        db.delete.assert_called_once_with(trade)
        self.client.cancel_order.assert_not_called()
        self.client.open_market.assert_not_called()
        self.engine.tg.send.assert_not_called()

    def test_fill_opens_trade_registers_trail_and_restarts_hold_clock(self):
        trade = self.place()
        self.client.order_state.return_value = dict(status='Filled', filled_qty=trade.qty, avg_price=100)
        self.later(2)
        self.engine.manage_pending(Mock(), self.bot, '', '', trade)
        self.assertEqual(trade.status, 'open')
        self.assertEqual(trade.opened_at, NOW + timedelta(minutes=2))
        self.client.cancel_order.assert_not_called()
        self.client.set_trailing_stop.assert_called_once()
        self.engine.tg.send.assert_called_once()

    def test_partial_fill_keeps_only_filled_size_after_cancel(self):
        trade = self.place()
        self.client.order_state.side_effect = [dict(status='PartiallyFilled', filled_qty=.004, avg_price=100),
                                               dict(status='PartiallyFilledCanceled', filled_qty=.004, avg_price=100)]
        self.later(3)
        self.engine.manage_pending(Mock(), self.bot, '', '', trade)
        self.client.cancel_order.assert_called_once()
        self.assertEqual(trade.status, 'open')
        self.assertEqual(trade.qty, .004)
        self.assertAlmostEqual(trade.margin, 100*.004/trade.leverage)

    def test_stopping_bot_cancels_resting_order_immediately(self):
        trade = self.place()
        self.client.order_state.side_effect = [dict(status='New', filled_qty=0, avg_price=0),
                                               dict(status='Cancelled', filled_qty=0, avg_price=0)]
        self.bot.status = 'stopping'
        db = Mock()
        self.engine.manage_pending(db, self.bot, '', '', trade)
        self.client.cancel_order.assert_called_once()
        db.delete.assert_called_once_with(trade)

    def test_order_missing_from_bybit_waits_then_gives_up(self):
        trade = self.place()
        self.client.order_state.return_value = None
        db = Mock()
        self.later(4)
        self.engine.manage_pending(db, self.bot, '', '', trade)
        db.delete.assert_not_called()
        self.later(9)
        self.engine.manage_pending(db, self.bot, '', '', trade)
        db.delete.assert_called_once_with(trade)


if __name__ == '__main__':
    unittest.main()


class ScanConfirmTests(unittest.TestCase):
    def scan(self, higher_closes, confirm=15):
        client = Mock()
        engine = Engine(client=client, clock=lambda: NOW.timestamp())
        engine.universe, engine.refreshed_at = [{'symbol': 'T', 'turnover': 1}], NOW.timestamp()
        candle = engine.closed_candle_start()
        last_hour = (int(NOW.timestamp()*1000) - 3000) // 3_600_000 * 3_600_000 - 3_600_000

        def bars(symbol, interval, limit, now_ms):
            if interval == '60':
                return [[last_hour, 1, 1, 1, 1, 1]]
            if interval == str(confirm):
                return [[i, c, c, c, c, 1] for i, c in enumerate(higher_closes)]
            return [[candle, 1, 1, 1, 1, 1]]
        client.candles.side_effect = bars
        signal = Signal('T', 'Buy', 100, .5, 55, 95, 1, candle)
        with patch.object(settings, 'bot_trend_confirm_minutes', confirm), \
             patch.object(settings, 'bot_exit_policy', 'legacy'), \
             patch('app.bot.strategy.evaluate', return_value=signal):
            return engine.scan(Mock(), candle), client

    def test_signal_kept_when_higher_trend_agrees(self):
        signals, _ = self.scan([100 + i*.1 for i in range(60)])
        self.assertEqual([s.symbol for s in signals], ['T'])

    def test_signal_dropped_when_higher_trend_disagrees(self):
        signals, _ = self.scan([100 - i*.1 for i in range(60)])
        self.assertEqual(signals, [])

    def test_check_off_makes_no_extra_request(self):
        signals, client = self.scan([], confirm=0)
        self.assertEqual(len(signals), 1)
        self.assertNotIn('0', [c.args[1] for c in client.candles.call_args_list])


class MissingOrderTests(LimitEntryEngineTests):
    def test_missing_order_with_visible_position_becomes_trade(self):
        trade = self.place()
        self.client.order_state.return_value = None
        self.client.open_positions.return_value = [dict(symbol='T', side='Buy', size=.004, entry_price=100,
                                                        take_profit=0)]
        self.later(9)
        db = Mock()
        self.engine.manage_pending(db, self.bot, '', '', trade)
        db.delete.assert_not_called()
        self.assertEqual(trade.status, 'open')
        self.assertEqual(trade.qty, .004)

    def test_bingx_depth_check_accepts_a_book_that_only_the_early_trail_would_fail(self):
        # BingX Demo books sit ~0.25% under mark: too far for a +0.05% early trail,
        # close enough for the +0.5R trail BingX actually uses.
        self.engine.venue_name = "BingX"
        self.client._site.return_value = "demo trading"
        self.client.leverage_limit.return_value = 5
        self.client.entry_capacity.return_value = (1000, 100000)
        now = self.engine.now_ms()
        self.client.entry_quote.return_value = dict(bid=99.75, ask=100.1, exchange_ms=now, depth={
            "mark": dict(price=100, observed_ms=now), "bids": [[99.75, 1000]], "asks": [[100.1, 1000]]})
        with patch.object(settings, "bot_exit_policy", "risk_reward_v2"):
            trade = self.place("Buy")
        self.assertIsNotNone(trade)
        self.assertEqual(trade.signal["paper_entry"]["exit_depth"]["action"], "keep")
        self.assertEqual(trade.signal["exit_policy"]["activation_risk"], .5)

