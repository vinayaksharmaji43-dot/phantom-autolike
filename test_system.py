# test_system.py
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import phantom_autolike as bot

class TestOrderSystem(unittest.TestCase):
    def setUp(self):
        bot.init_db()

    def test_database_table(self):
        with bot.db() as c:
            tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            self.assertIn('order_channel_notifications', tables)
            cols = [r['name'] for r in c.execute("PRAGMA table_info(order_channel_notifications)")]
            self.assertIn('order_id', cols)
            self.assertIn('chat_id', cols)
            self.assertIn('message_id', cols)
            self.assertIn('sent_at', cols)

    def test_settings_and_masking(self):
        self.assertEqual(bot.mask_secret(''), 'Not configured')
        self.assertEqual(bot.mask_secret('1234567890:ABCdefGHIjklMNO'), '1234...lMNO')
        bot.set_setting('order_notify_chat_id', '-100999888777')
        self.assertEqual(bot.order_notify_chat_id(), '-100999888777')
        bot.set_setting('order_notify_enabled', '1')
        self.assertTrue(bot.order_notify_enabled())

    def test_upi_environment_and_backup_fallback(self):
        # When DB has no setting, fallback to env var
        with bot.db() as c:
            c.execute("DELETE FROM settings WHERE key='temp_custom_key'")
        with patch.dict(os.environ, {'TEMP_CUSTOM_KEY': 'env_recovered_value'}):
            self.assertEqual(bot.setting('temp_custom_key'), 'env_recovered_value')

        # Test persistence backup save and load
        bot.save_setting_to_backup('temp_backup_key', 'backup_val_123')
        backup = bot.load_settings_from_backup()
        self.assertEqual(backup.get('temp_backup_key'), 'backup_val_123')
        with bot.db() as c:
            c.execute("DELETE FROM settings WHERE key='temp_backup_key'")
        self.assertEqual(bot.setting('temp_backup_key'), 'backup_val_123')

    def test_status_normalization(self):
        self.assertEqual(bot.normalize_order_status('new'), 'new')
        self.assertEqual(bot.normalize_order_status('pending'), 'new')
        self.assertEqual(bot.normalize_order_status('WAITING_FOR_SCREENSHOT'), 'new')
        self.assertEqual(bot.normalize_order_status('PAYMENT_PENDING'), 'new')
        self.assertEqual(bot.normalize_order_status('in_progress'), 'processing')
        self.assertEqual(bot.normalize_order_status('processing'), 'processing')
        self.assertEqual(bot.normalize_order_status('completed'), 'completed')
        self.assertEqual(bot.normalize_order_status('COMPLETED'), 'completed')
        self.assertEqual(bot.normalize_order_status('cancelled'), 'cancelled')

    def test_status_badges(self):
        self.assertEqual(bot.get_status_badge('new'), '🆕 NEW')
        self.assertEqual(bot.get_status_badge('processing'), '⚙️ PROCESSING')
        self.assertEqual(bot.get_status_badge('completed'), '✅ COMPLETED')
        self.assertEqual(bot.get_status_badge('cancelled'), '❌ CANCELLED')

    def test_all_order_rows_and_ordering(self):
        rows = bot.all_order_rows('all')
        self.assertTrue(len(rows) >= 3, f"Expected at least 3 orders, got {len(rows)}")
        # Check automatic serial numbers 1, 2, 3...
        for idx, r in enumerate(rows, 1):
            self.assertEqual(r['serial'], idx)
        
        # Check sorted newest first
        for i in range(len(rows) - 1):
            t1 = rows[i]['created_at'] or ''
            t2 = rows[i+1]['created_at'] or ''
            self.assertTrue(t1 >= t2, f"Ordering failed: {t1} < {t2}")

        # Check completed orders are included in all
        completed_in_all = [r for r in rows if r['status'] == 'completed']
        self.assertTrue(len(completed_in_all) >= 1, "Completed orders must not disappear from All Orders!")

        # Check filter 'completed'
        completed_rows = bot.all_order_rows('completed')
        for r in completed_rows:
            self.assertEqual(r['status'], 'completed')
        self.assertTrue(len(completed_rows) >= 1)

        # Check search functionality
        search_by_uid = bot.all_order_rows('all', search_query='9381348401')
        self.assertTrue(any(r['ff_uid'] == '9381348401' for r in search_by_uid))

        search_by_name = bot.all_order_rows('all', search_query='Aryan')
        self.assertTrue(any('Aryan' in r['player_name'] for r in search_by_name))

        search_by_order_id = bot.all_order_rows('all', search_query='AL-1')
        self.assertTrue(any(r['ref'] == 'AL-1' for r in search_by_order_id))

    def test_member_notification_text(self):
        sample_order = {'id': 99, 'ff_uid': '12345678', 'target_likes': 1000, 'duration_days': 7}
        proc_text = bot.build_order_status_notification('legacy', sample_order, 'processing')
        self.assertIn("Your order is now being processed.", proc_text)
        self.assertIn("12345678", proc_text)
        self.assertIn("AL-99", proc_text)

        comp_text = bot.build_order_status_notification('legacy', sample_order, 'completed')
        self.assertIn("Your order has been successfully completed.", comp_text)
        self.assertIn("12345678", comp_text)
        self.assertIn("AL-99", comp_text)

    def test_group_notification_format_and_keyboard(self):
        sample_order = {
            'id': 101, 'user_id': 888123, 'ff_uid': '55667788',
            'player_name': 'TestHero', 'target_likes': 2500,
            'duration_days': None, 'price_minor': 10000,
            'status': 'new', 'created_at': '2026-11-23 10:00:00'
        }
        msg = bot.format_order_group_notification('legacy', sample_order)
        self.assertIn("Member Name:", msg)
        self.assertIn("TestHero", msg)
        self.assertIn("Member UID (TG):", msg)
        self.assertIn("888123", msg)
        self.assertIn("Free Fire UID:", msg)
        self.assertIn("55667788", msg)
        self.assertIn("Order ID / Ticket ID:", msg)
        self.assertIn("AL-101", msg)
        self.assertIn("Order Details:", msg)
        self.assertIn("2,500 Likes", msg)
        self.assertIn("Order Date & Time:", msg)
        self.assertIn("Current Order Status:", msg)
        self.assertIn("🆕 NEW", msg)

        kb = bot.build_order_group_keyboard('legacy', 101)
        buttons = [b.text for row in kb.inline_keyboard for b in row]
        self.assertIn("⚙️ PROCESSING", buttons)
        self.assertIn("✅ COMPLETED", buttons)
        self.assertIn("👁️ VIEW ORDER", buttons)


class TestAsyncOrderFlows(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bot.init_db()

    async def test_unified_status_update_and_duplicate_prevention(self):
        admin = SimpleNamespace(id=111, username='superadmin', first_name='Super Admin')
        mock_bot = SimpleNamespace(
            send_message=AsyncMock(return_value=True),
            edit_message_text=AsyncMock(return_value=True)
        )
        context = SimpleNamespace(bot=mock_bot)

        # 1. Update order 2 (which is 'new'/'pending') to processing
        success, msg, order, notify_ok = await bot.update_order_status_unified(
            'legacy', 2, 'processing', admin, context
        )
        self.assertTrue(success, f"Failed to update status: {msg}")
        self.assertTrue(notify_ok)
        mock_bot.send_message.assert_called()
        call_text = mock_bot.send_message.call_args[0][1]
        self.assertIn("Your order is now being processed.", call_text)

        # 2. Try updating again to processing -> MUST prevent duplicate notification!
        mock_bot.send_message.reset_mock()
        dup_success, dup_msg, dup_order, dup_notify = await bot.update_order_status_unified(
            'legacy', 2, 'processing', admin, context
        )
        self.assertFalse(dup_success, "Duplicate status update must be rejected")
        self.assertIn("already in PROCESSING status", dup_msg)
        mock_bot.send_message.assert_not_called()  # NO duplicate notification sent!

        # 3. Update to completed
        mock_bot.send_message.reset_mock()
        comp_success, comp_msg, comp_order, comp_notify = await bot.update_order_status_unified(
            'legacy', 2, 'completed', admin, context
        )
        self.assertTrue(comp_success)
        self.assertTrue(comp_notify)
        mock_bot.send_message.assert_called()
        comp_call_text = mock_bot.send_message.call_args[0][1]
        self.assertIn("Your order has been successfully completed.", comp_call_text)

        # Reset order 2 back to pending for test hygiene
        with bot.db() as c:
            c.execute("UPDATE autolike_orders SET status='pending' WHERE id=2")

    async def test_custom_manual_message_to_member(self):
        mock_bot = SimpleNamespace(
            send_message=AsyncMock(return_value=True)
        )
        delivered, note = await bot.send_custom_order_message(
            mock_bot, 8411327187, 'AL-2', '2237799070', 'Please check your FF inbox.'
        )
        self.assertTrue(delivered)
        self.assertEqual(note, "Delivered")
        mock_bot.send_message.assert_called()
        msg_text = mock_bot.send_message.call_args[0][1]
        self.assertIn("MESSAGE FROM ADMIN REGARDING YOUR ORDER", msg_text)
        self.assertIn("Please check your FF inbox.", msg_text)

    async def test_show_all_orders_keeps_all_orders_visible(self):
        # Test that when an order is selected, other orders DO NOT disappear!
        mock_message = SimpleNamespace(
            reply_text=AsyncMock(return_value=SimpleNamespace(chat_id=123, message_id=456))
        )
        context = SimpleNamespace(
            user_data={},
            bot=SimpleNamespace(edit_message_text=AsyncMock())
        )

        # View without selection
        await bot.show_all_orders(mock_message, context, status_filter='all', page=0)
        sent_text = mock_message.reply_text.call_args[0][0]
        self.assertIn("<b>1.</b>", sent_text)
        self.assertIn("<b>2.</b>", sent_text)
        self.assertIn("<b>3.</b>", sent_text)

        orders = bot.all_order_rows('all')
        self.assertTrue(len(orders) >= 3)
        target_ref = orders[0]['ref']

        # View WITH selection of the first order on page 0
        mock_message.reply_text.reset_mock()
        context.user_data['admin_panel_message_id'] = 456
        context.user_data['admin_panel_chat_id'] = 123
        await bot.show_all_orders(mock_message, context, status_filter='all', page=0, selected_ref=target_ref)
        edited_text = context.bot.edit_message_text.call_args[1]['text']
        
        # Verify that ALL orders 1, 2, 3 remain visible in the list!
        self.assertIn("<b>1.</b>", edited_text)
        self.assertIn("<b>2.</b>", edited_text)
        self.assertIn("<b>3.</b>", edited_text)
        self.assertIn("[OPEN]", edited_text)
        # And the details section is shown below
        self.assertIn(f"ORDER DETAILS: {target_ref}", edited_text)
        self.assertIn("Free Fire UID:", edited_text)

        # Close details
        context.bot.edit_message_text.reset_mock()
        await bot.show_all_orders(mock_message, context, status_filter='all', page=0, selected_ref=None)
        closed_text = context.bot.edit_message_text.call_args[1]['text']
        self.assertIn("<b>1.</b>", closed_text)
        self.assertIn("<b>2.</b>", closed_text)
        self.assertIn("<b>3.</b>", closed_text)
        self.assertNotIn(f"ORDER DETAILS: {target_ref}", closed_text)

    async def test_bot_menu_commands_configuration(self):
        mock_bot = SimpleNamespace(
            set_my_commands=AsyncMock()
        )
        application = SimpleNamespace(
            bot_data={},
            bot=mock_bot
        )
        await bot.post_init(application)
        mock_bot.set_my_commands.assert_called_once()
        commands = mock_bot.set_my_commands.call_args[0][0]
        cmd_tuples = [(c.command, c.description) for c in commands]
        self.assertEqual(cmd_tuples, [('start', 'Start'), ('buy', 'Buy AutoLike')])

    async def test_confirm_shop_order_recovers_empty_session(self):
        # 1. Recover from callback_data (e.g. shop:confirm:1000:2237799070) with empty user_data
        context = SimpleNamespace(
            user_data={},
            bot=SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
        )
        mock_msg = SimpleNamespace(
            reply_text=AsyncMock(),
            edit_reply_markup=AsyncMock(),
            chat_id=12345
        )
        q = SimpleNamespace(
            from_user=SimpleNamespace(id=999888, username='testbuyer', full_name='Test Buyer'),
            data='shop:confirm:1000:2237799070',
            message=mock_msg
        )
        # Set up UPI ID so order creation proceeds
        bot.set_setting('upi_id', 'test@upi')
        with patch('phantom_autolike.deliver_payment_screen', new=AsyncMock()):
            await bot.confirm_shop_order(q, context)
        
        # Verify order was created in database!
        with bot.db() as c:
            order = c.execute("SELECT * FROM shop_orders WHERE ff_uid='2237799070' ORDER BY created_at DESC LIMIT 1").fetchone()
            self.assertIsNotNone(order)
            self.assertEqual(order['likes'], 1000)
            self.assertEqual(order['user_id'], 999888)

        # 2. Recover from message.text when data is legacy 'shop:confirm' and empty user_data
        context2 = SimpleNamespace(
            user_data={},
            bot=SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
        )
        mock_msg2 = SimpleNamespace(
            reply_text=AsyncMock(),
            edit_reply_markup=AsyncMock(),
            chat_id=12345,
            text="🔰 PHANTOM AUTOLIKE ORDER\n\n❤️ Package: 2K Likes\n🆔 Free Fire UID: 9988776655\n💰 Amount: ₹90.00\n\n👇 Confirm your order."
        )
        q2 = SimpleNamespace(
            from_user=SimpleNamespace(id=777666, username='testbuyer2', full_name='Test Buyer 2'),
            data='shop:confirm',
            message=mock_msg2
        )
        with patch('phantom_autolike.deliver_payment_screen', new=AsyncMock()):
            await bot.confirm_shop_order(q2, context2)

        with bot.db() as c:
            order2 = c.execute("SELECT * FROM shop_orders WHERE ff_uid='9988776655' ORDER BY created_at DESC LIMIT 1").fetchone()
            self.assertIsNotNone(order2)
            self.assertEqual(order2['likes'], 2000)
            self.assertEqual(order2['user_id'], 777666)


if __name__ == '__main__':
    unittest.main()
