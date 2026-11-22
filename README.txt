PHANTOM AUTOLIKE
================

This project is an admin-managed Telegram bot for UID registration, manual AutoLike
order tracking, custom-emoji templates, channel operations, support tickets,
broadcasts, and scheduled messages.

REQUIREMENTS
------------
- Python 3.10 or later
- python-telegram-bot 22.7 or later (22.x)
- A Telegram bot token from @BotFather
- The bot's original owner's numeric Telegram user ID

INSTALL AND CONFIGURE
---------------------
1. Extract the project ZIP into a folder.
2. Install dependencies:
       python -m pip install -r requirements.txt
3. Copy .env.example to a new file named .env.
4. Edit .env and set:
       BOT_TOKEN=your_bot_token
       ADMIN_ID=your_numeric_telegram_user_id
       CHANNEL_LINK=
       CHANNEL_ID=
       DB_NAME=phantom_bot.db
   Keep .env private. Never send or publish the bot token. If it is exposed,
   revoke it with @BotFather and replace it.
5. Start the bot:
       python phantom_autolike.py

ANDROID / TERMUX
----------------
1. Install Termux from a trusted source and open it.
2. Install Python and unzip:
       pkg update
       pkg install python unzip
3. Extract the project ZIP, then change into the extracted folder:
       cd /path/to/phantom-autolike
4. Install dependencies:
       python -m pip install -r requirements.txt
5. Create and edit the private configuration:
       cp .env.example .env
       nano .env
   Set BOT_TOKEN and ADMIN_ID; optionally set CHANNEL_LINK and CHANNEL_ID.
   Save in nano with Ctrl+O, Enter, then exit with Ctrl+X.
6. Start:
       python phantom_autolike.py
7. Stop with Ctrl+C. Restart by running the same start command again.

Termux may stop background processes to save battery. A VPS or another always-on
host is required if the bot must remain online continuously; keeping Termux open
and preventing Android battery optimization may help, but does not guarantee
24/7 uptime.

RAILWAY DEPLOYMENT
------------------
- The repository includes a Dockerfile so Railway can build the Python bot
  without relying on Railpack's language detection.
- In the Railway service Variables tab, add BOT_TOKEN and ADMIN_ID from your
  private .env. Do not commit or upload .env.
- Attach a persistent Railway volume mounted at /data, then set
  DB_NAME=/data/phantom_bot.db to retain SQLite data across deployments.
- This bot uses Telegram long polling. Run only one active instance per bot
  token; running the same token locally and on Railway causes polling conflicts.

ADMIN COMMANDS
--------------
/admin
/adminhelp
/setprice DAYS PRICE_IN_RUPEES
/removeprice DAYS
/pricelist
/pendingorders
/setlikeprice LIKES PRICE_IN_RUPEES
/addpackage LIKES PRICE_IN_RUPEES
/delpackage LIKES
/shopprices
/orders
/allorders
/allorderinfo ORDER_ID
/pending
/orderstats
/orderinfo ORDER_ID
/setorderstatus ORDER_ID PROCESSING|COMPLETED|CANCELLED
/paymenthistory [pending|approved|rejected|all]
/paymentsettings
/setupi UPI_ID
/showupi
/removeupi
/setscanner (reply to a QR image)
/showscanner
/removescanner
/pendingpayments
/addadmin USER_ID
/removeadmin USER_ID
/listadmins
/registeruid
/unregisteruid FF_UID
/uidinfo FF_UID
/setautolike FF_UID LIKES USER_TG_ID PLAYER_NAME
/updatelikes FF_UID LIKES
/completeautolike FF_UID
/stopautolike FF_UID
/orderstatus FF_UID
/addemojipack https://t.me/addemoji/PackShortName
/listemojipacks
/setmessage
/registrationtemplate
/likeupdatetemplate
/automaticuidupdate
/senduid FF_UID
/forwarduid FF_UID
/setchannel https://t.me/PublicChannel
/setchannel CHANNEL_ID INVITE_LINK
/channelinfo
/testchannel
/forward (reply to a source message)
/send USER_TG_ID MESSAGE
/broadcast subscribers|all|channel|both MESSAGE
/schedule subscribers|channel|both YYYY-MM-DDTHH:MM MESSAGE
/scheduled
/cancelschedule MESSAGE_ID
/stats
/users
/tickets
/history
/backup
/myorders

LIKES-BASED SHOP AND MANUAL PAYMENTS
------------------------------------
- `/buy` and the BUY AUTOLIKE button open the likes-based shop. The customer
  chooses a package, enters a 6–20 digit UID, reviews the current database
  price, and confirms before any order/payment record is created.
- Default shop packages are 1K/2K/3K/4K/5K/10K likes at ₹50/₹90/₹140/₹190/
  ₹240/₹490. Shop prices are stored separately from the legacy duration-based
  packages and are seeded only once; the existing `/setprice DAYS AMOUNT` and
  `/prices` behavior for duration plans is preserved.
- Admins can add or edit a shop package using `/addpackage LIKES AMOUNT` or
  `/setlikeprice LIKES AMOUNT`; `/delpackage LIKES` removes one.
  Admin Panel > PAYMENT & PRICING has package, UPI, QR, pending proof, and
  payment-history controls. A custom price immediately updates `/buy`.
- Configure UPI using `/setupi UPI_ID`. For a QR, send a photo or an image file
  to the bot and reply to it with `/setscanner`, or use the admin panel and
  upload the image when prompted. QR and UPI settings are saved in SQLite.
  Orders snapshot their price, UPI ID, and QR file ID, so later changes do not
  modify existing orders.
- After confirmation, the bot creates a unique `PH-XXXXXXXX` order, displays
  the QR code, tap-to-copy UPI ID (`<code>...</code>` and a Copy button), an order-specific
  `upi://pay` intent, and a compulsory screenshot-upload button. If no custom scanner QR
  is configured, the bot automatically generates and sends a dynamic UPI QR code.
- A screenshot changes the order to PAYMENT_PENDING and is sent as a photo to
  admins with approval/rejection buttons. Screenshots are not payment proof by
  themselves: only an authorized admin can approve. Approval marks payment PAID
  and order PROCESSING; it does not claim that likes have been delivered.
- `/pendingpayments` retries sending outstanding payment proofs;
  `/paymenthistory [pending|approved|rejected|all]` filters shop payments;
  `/orders`, `/orderstats`, and `/orderinfo ORDER_ID` inspect shop orders.
  `/allorders` shows all historical AutoLike and shop orders with All, Pending,
  Processing, Completed, Cancelled, and Failed filters; `/allorderinfo ORDER_ID`
  combines details and status actions.
  `/setorderstatus ORDER_ID PROCESSING|COMPLETED|CANCELLED` only permits safe
  forward status transitions and notifies the buyer. Customers can resume
  screenshot submission from `/myorders` after a bot restart.
- The new shop tables are created without deleting or resetting existing
  tables, UID links, duration orders, settings, or other bot data.

CUSTOMER DYNAMIC AUTO-LIKE PRICING
----------------------------------
- The legacy duration-plan Order Likes button shows the AUTOLIKE PRICE LIST and
  one full-width, colored button per configured duration package.
- Default packages are 7/15/30/60/90 days at ₹50/₹90/₹150/₹280/₹400.
  Each package is 220 likes/day. `/prices` displays the current list.
- Admins can update a duration in Admin Panel > Pricing & Requests or with
  `/setprice DAYS AMOUNT` (for example, `/setprice 7 60` or `/setprice 30 180`).
  `/removeprice DAYS` removes a duration; `/pricelist` shows current prices.
- A buyer selects a package, enters an FF UID already linked to their Telegram
  account by an admin, reviews the total price, and confirms the request.
  The bot then displays the configured UPI ID and QR, and requires a payment
  screenshot before admins can approve or reject payment.
- Prices, order requests, payment settings, and screenshot file IDs are stored
  in SQLite. Each order snapshots its amount, UPI ID, and QR so later admin
  changes only affect future orders. Screenshot images are not automatically
  verified; only an admin's approval marks an order paid. Likes are not
  automatically delivered or verified.

PAYMENT SETUP
-------------
- Set or change the UPI handle with `/setupi phantom@upi`; use `/showupi` to
  view it or `/removeupi` to remove it. Only admins can use these commands.
- To save a QR, send the QR image to the bot, reply to that image with
  `/setscanner`. `/showscanner` previews the saved QR and `/removescanner`
  removes it. A bad or non-photo reply does not replace the saved image.
- Configure at least a UPI ID with `/setupi`. An uploaded custom scanner QR
  (`/setscanner`) is optional: if no custom QR is set or if delivering the custom
  image fails, the bot automatically generates and sends a dynamic UPI QR code
  with the exact order details. Customer orders remain unpaid until a buyer uploads
  a screenshot and an admin presses APPROVE PAYMENT. Use `/pendingpayments` to
  resend any proofs awaiting review.
- The database stores Telegram's photo `file_id`, not a local QR file path.

ADMIN ACCESS AND DASHBOARD
--------------------------
- ADMIN_ID is the original owner. Only the original owner can add or remove
  administrators. Other admins are stored in SQLite and cannot manage admins.
- Admins also see an Admin Panel button below the regular /start menu; it opens
  the categorized inline dashboard. /admin opens the same dashboard.
  Navigation, prompts, and results
  edit the same dashboard message. Send the requested input as a separate
  message when prompted.
- /adminhelp lists the registered admin commands and their usage.
- Native blue, green, and red button styles are used where supported. Telegram
  clients released before February 9, 2026 may show their default button colors.
- Buyers cannot register or change UIDs; an admin links each UID to its buyer.

UID AND ORDER TRACKING
----------------------
- `/registeruid` (or Admin Panel > UID & Orders > Register UID) starts a guided
  form for Region, FF UID, Targeted Likes, Telegram User ID, FF Name, and FF
  Level. The final confirmation has Confirm, Edit, and Cancel. Telegram User ID
  is stored and linked to the UID, but is not shown in the confirmation.
- Confirming registration creates the AutoLike order in the existing order
  database and sends the customer the separate Registration Activation
  template. The legacy `/registeruid FF_UID USER_TG_ID PLAYER_NAME` form can
  still prefill those values and asks for the remaining fields.
- The Registration Activation template and AutoLike Update template each have
  separate immutable Original and editable Active copies. Admin Panel >
  Messages & Emoji > Registration activation template or Like-update template
  provides View Original, Edit Active, Preview, Save, and Reset to Original.
  Editing creates a draft; it becomes active only after Save. Registration
  variables: `{player_name}`, `{ff_uid}`, `{region}`, `{target_likes}`,
  `{ff_level}`. Like-update variables: `{player_name}`, `{ff_uid}`, `{region}`,
  `{before_likes}`, `{after_likes}`, `{ff_level}`, `{likes_given}`,
  `{target_likes}`, `{progress}`, and `{remaining}`. These templates are
  separate from `/setmessage`.
- When an admin message contains the PHANTOM AUTOLIKE SUCCESS fields (Player,
  UID, Region, Before Likes, After Likes, Likes Given), the bot finds the
  registered customer and active order, updates admin-reported progress, and
  immediately generates the saved Active Like Update report. The generated
  report has Send to Customer, Forward to Group, and Send to Both buttons. Group
  delivery uses the existing configured CHANNEL_ID. Progress is cumulative
  Likes Given against the order's Targeted Likes; remaining is never below zero.
- Admin Panel > AUTOMATION & DELIVERY > Start UID Update starts the same guided
  preview workflow; `/automaticuidupdate` is also available. Submitted fields
  can appear in any order. The panel separately controls automatic message
  detection and admin-message auto-delete; both settings persist in SQLite.
  Auto-delete defaults OFF, applies only to processed, non-command messages
  sent by admins, and skips messages needed for unfinished admin workflows. It
  never deletes bot-generated previews or success/error replies. Telegram
  permission errors are logged without interrupting the bot.
- Each Telegram update ID is stored before progress is counted, so redelivered
  updates cannot increase an order twice. Report records include previous and
  total progress, target completion, and remaining likes. Customer/channel
  delivery attempts are recorded in SQLite; duplicate successful or
  in-progress delivery callbacks are not sent twice. A delivery interrupted by
  a restart is marked unknown and is not automatically retried.
- `/allorders` lists all historical AutoLike and likes-shop orders with filters
  and pagination. `/allorderinfo ORDER_ID` displays combined details and allowed
  status actions. `/orderstats` counts all historical orders, reports confirmed
  revenue from paid orders, and reports admin-tracked/completed likes.
- No Free Fire AutoLike API is configured: the bot does not itself deliver or
  independently verify likes. Order messages and status labels do not claim
  that likes were delivered automatically.

CUSTOM EMOJI AND MESSAGE TEMPLATES
----------------------------------
- /addemojipack accepts a Telegram addemoji pack link. The bot uses
  getStickerSet to read actual custom emoji IDs and emoji mappings; it never
  invents IDs. Inaccessible packs or packs without usable mappings are rejected.
- /setmessage prompts for a text or supported media message and saves it in
  SQLite. It does not send the template while saving. Use it again to replace
  the template.
- On delivery, exact supported Unicode emoji matches become Telegram custom
  emoji entities. Unsupported emojis remain unchanged, and supported formatting
  entities are preserved where Telegram permits them. UTF-16 offsets are used.
- Telegram may not expose usable emoji metadata for every pack. The bot can
  only convert mappings returned by the Bot API.
- /senduid sends the saved template directly to the registered UID owner.
- /forwarduid sends it to the owner, then uses Telegram's forward operation on
  that exact sent message for the configured channel. It does not reconstruct
  the channel post from plain text. /senduid is the direct-only alternative.
  Forwarding may fail if the channel is inaccessible, the bot lacks permission,
  or Telegram restricts the message; the admin receives an error.

CHANNEL SETUP
-------------
- Public channel: /setchannel https://t.me/ChannelUsername
- Private channel: /setchannel -1001234567890 https://t.me/+InviteLink
- The bot checks that it is a channel administrator with posting permission
  before saving a usable channel configuration.
- A private invite link alone cannot reveal the private channel's internal ID.
  It can be saved as the join link, but a channel ID is still required for
  posting and membership checks.
- /channelinfo checks channel access and bot posting status. /testchannel sends
  a test post to the configured channel.
- New users are checked with Telegram's getChatMember method. Temporary API
  failures show a retry option instead of permanently denying access.

OTHER FEATURES
--------------
- Support accepts text, photos, videos, and documents; tickets and message
  history are stored in SQLite.
- Broadcasts can target subscribers, all registered bot users, the configured
  channel, or both subscribers and the channel. To send arbitrary text, media,
  or formatting, run `/broadcast TARGET` and then send the message as the next
  message. The dashboard offers audience buttons, so a target does not need to
  be typed; text aliases such as `all users` and `all user` are also accepted.
  Broadcast input is copied with Telegram's copy operation so captions and
  entities are retained; unsupported/protected messages are reported as failed
  deliveries. Successes and failures are counted and recorded.
- Scheduled messages are stored in SQLite and picked up after restart. Pending
  jobs are claimed before sending to avoid duplicate delivery. Times without a
  timezone use the host's local timezone.
- /stats reports users, subscribers, UIDs, orders, open tickets, broadcasts,
  and scheduled messages.
- /backup creates a consistent SQLite backup and sends it to the admin.
- Existing databases are migrated in place; startup does not delete or reset
  existing tables.

PRIVACY AND LIMITATIONS
-----------------------
- The bot can direct-message a buyer only if Telegram permits the message; a
  buyer who has never started the bot or has blocked it may not receive it.
- Channel posting and membership checks require suitable bot permissions.
- Forwarded messages retain Telegram's normal forwarding attribution. Telegram
  may restrict forwarding protected content; the bot reports forwarding errors.
- Keep .env and the SQLite database private. Do not include either in a public
  project ZIP or share them with others.
