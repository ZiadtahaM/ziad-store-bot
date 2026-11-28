"""Telegram store bot (aiogram 3). Token from env BOT_TOKEN, admins from ADMIN_IDS (comma separated Telegram user ids).
Products: products.json. Payments/refund text: config.json. Texts: strings.json. Orders: SQLite (STORE_DB)."""
import asyncio, json, logging, os, sqlite3
from pathlib import Path
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

BASE = Path(__file__).parent
S = json.loads((BASE / "strings.json").read_text(encoding="utf-8"))
CFG = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
CAT = json.loads((BASE / "products.json").read_text(encoding="utf-8"))
PRODUCTS = {p["id"]: p for p in CAT["products"]}
ADMINS = [int(x) for x in os.environ.get("ADMIN_IDS", "").split(",") if x.strip()]
DB = sqlite3.connect(os.environ.get("STORE_DB", str(BASE / "store.db")), check_same_thread=False)
DB.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, lang TEXT DEFAULT 'ar', state TEXT, ctx TEXT);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, product_id TEXT, method TEXT, status TEXT DEFAULT 'new', price TEXT);
CREATE TABLE IF NOT EXISTS relay(admin_msg_id INTEGER, admin_id INTEGER, user_id INTEGER, PRIMARY KEY(admin_msg_id, admin_id));
""")


def lang(uid):
    r = DB.execute("SELECT lang FROM users WHERE id=?", (uid,)).fetchone()
    return r[0] if r else "ar"


def set_user(uid, **kw):
    DB.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,))
    for k, v in kw.items():
        DB.execute(f"UPDATE users SET {k}=? WHERE id=?", (v, uid))
    DB.commit()


def get_state(uid):
    r = DB.execute("SELECT state, ctx FROM users WHERE id=?", (uid,)).fetchone()
    return (r[0], r[1]) if r else (None, None)


def t(key, l, **kw):
    return S[key][l].format(**kw)


def name(p, l):
    return p["name"][l]


def price_text(p, l):
    if p.get("price") is None:
        return t("price_unset", l)
    return t("price_line", l, price=p["price"], cur=CAT.get("currency") or "")


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def btn(text, data=None, url=None):
    return InlineKeyboardButton(text=text, callback_data=data, url=url)


def main_menu(l):
    return kb([[btn(t("btn_products", l), "cats")],
               [btn(t("btn_orders", l), "orders"), btn(t("btn_support", l), "support")],
               [btn(t("btn_refund", l), "refund"), btn(t("btn_lang", l), "lang")]])


def home_row(l):
    return [btn(t("btn_home", l), "home")]


bot = None
dp = Dispatcher()


@dp.message(CommandStart())
async def start(m: Message):
    set_user(m.from_user.id, state=None)
    await m.answer(S["pick_lang"]["ar"], reply_markup=kb([[btn("العربية", "setlang:ar"), btn("English", "setlang:en")]]))


@dp.callback_query(F.data.startswith("setlang:"))
async def setlang(c: CallbackQuery):
    l = c.data.split(":")[1]
    set_user(c.from_user.id, lang=l, state=None)
    await c.message.edit_text(t("welcome", l), reply_markup=main_menu(l))
    await c.answer()


@dp.callback_query(F.data == "lang")
async def toggle(c: CallbackQuery):
    l = "en" if lang(c.from_user.id) == "ar" else "ar"
    set_user(c.from_user.id, lang=l)
    await c.message.edit_text(t("welcome", l), reply_markup=main_menu(l))
    await c.answer()


@dp.callback_query(F.data == "home")
async def home(c: CallbackQuery):
    l = lang(c.from_user.id)
    set_user(c.from_user.id, state=None)
    await c.message.edit_text(t("welcome", l), reply_markup=main_menu(l))
    await c.answer()


@dp.callback_query(F.data == "cats")
async def cats(c: CallbackQuery):
    l = lang(c.from_user.id)
    rows = [[btn(x["name"][l], "c:" + x["id"])] for x in CAT["categories"]]
    rows.append(home_row(l))
    await c.message.edit_text(t("choose_cat", l), reply_markup=kb(rows))
    await c.answer()


@dp.callback_query(F.data.startswith("c:"))
async def category(c: CallbackQuery):
    l = lang(c.from_user.id)
    cid = c.data[2:]
    rows = [[btn(name(p, l), "p:" + p["id"])] for p in CAT["products"] if p["category"] == cid]
    rows.append([btn(t("btn_back", l), "cats"), btn(t("btn_home", l), "home")])
    await c.message.edit_text(t("choose_product", l), reply_markup=kb(rows))
    await c.answer()


@dp.callback_query(F.data.startswith("p:"))
async def product(c: CallbackQuery):
    l = lang(c.from_user.id)
    p = PRODUCTS[c.data[2:]]
    free = p.get("type") == "free"
    text = f"{name(p, l)}\n\n{p['desc'][l]}\n\n" + ("" if free else price_text(p, l) + "\n") + t("disclaimer", l)
    rows = []
    if free:
        rows.append([btn(t("btn_free", l), "free:" + p["id"])])
    elif p.get("price") is not None:
        rows.append([btn(t("btn_buy", l), "buy:" + p["id"])])
    else:
        rows.append([btn(t("btn_ask", l), "support")])
    if p.get("booking_url"):
        rows.append([btn(t("btn_book", l), url=p["booking_url"])])
    rows.append([btn(t("btn_back", l), "c:" + p["category"]), btn(t("btn_home", l), "home")])
    await c.message.edit_text(text, reply_markup=kb(rows))
    await c.answer()


@dp.callback_query(F.data.startswith("free:"))
async def free(c: CallbackQuery):
    l = lang(c.from_user.id)
    p = PRODUCTS[c.data[5:]]
    url = (p.get("delivery") or {}).get("url", "")
    if p.get("type") != "free" or not url:
        await c.answer(t("free_pending", l), show_alert=True)
        return
    await c.message.answer(t("free_sent", l) + "\n" + url)
    await c.answer()


def enabled_methods():
    return [m for m in CFG["payment_methods"] if m.get("enabled")]


@dp.callback_query(F.data.startswith("buy:"))
async def buy(c: CallbackQuery):
    uid, l = c.from_user.id, lang(c.from_user.id)
    p = PRODUCTS[c.data[4:]]
    if p.get("price") is None:
        await c.answer(t("price_unset", l), show_alert=True)
        return
    methods = enabled_methods()
    if not methods:
        await c.message.edit_text(t("no_payment", l), reply_markup=kb([[btn(t("btn_support", l), "support")], home_row(l)]))
        await c.answer()
        return
    cur = DB.execute("INSERT INTO orders(user_id, product_id, price) VALUES(?,?,?)", (uid, p["id"], str(p["price"])))
    DB.commit()
    oid = cur.lastrowid
    rows = [[btn(m["name"][l], f"pay:{oid}:{m['id']}")] for m in methods]
    rows.append([btn(t("btn_cancel", l), "home")])
    await c.message.edit_text(t("choose_payment", l, oid=oid, name=name(p, l), price=p["price"], cur=CAT.get("currency") or ""), reply_markup=kb(rows))
    await c.answer()


@dp.callback_query(F.data.startswith("pay:"))
async def pay(c: CallbackQuery):
    l = lang(c.from_user.id)
    _, oid, mid = c.data.split(":")
    m = next(x for x in CFG["payment_methods"] if x["id"] == mid)
    DB.execute("UPDATE orders SET method=? WHERE id=? AND user_id=?", (mid, oid, c.from_user.id))
    DB.commit()
    await c.message.edit_text(t("pay_howto", l, oid=oid, method=m["name"][l], instructions=m["instructions"][l]),
                              reply_markup=kb([[btn(t("btn_paid", l), "paid:" + oid)], [btn(t("btn_cancel", l), "home")]]))
    await c.answer()


@dp.callback_query(F.data.startswith("paid:"))
async def paid(c: CallbackQuery):
    l = lang(c.from_user.id)
    set_user(c.from_user.id, state="proof", ctx=c.data[5:])
    await c.message.answer(t("send_proof", l))
    await c.answer()


@dp.callback_query(F.data == "support")
async def support(c: CallbackQuery):
    l = lang(c.from_user.id)
    set_user(c.from_user.id, state="support", ctx=None)
    await c.message.answer(t("support_prompt", l) + "\n" + CFG["support_hint"][l])
    await c.answer()


@dp.callback_query(F.data == "refund")
async def refund(c: CallbackQuery):
    l = lang(c.from_user.id)
    pol = CFG["refund_policy"][l].strip()
    text = t("refund_text", l, policy=pol) if pol else t("refund_unset", l)
    rows = [[btn(f"{t('btn_refund_req', l)} {o[0]}", f"rr:{o[0]}")] for o in
            DB.execute("SELECT id FROM orders WHERE user_id=? AND status='paid'", (c.from_user.id,)).fetchall()]
    rows.append([btn(t("btn_support", l), "support")])
    rows.append(home_row(l))
    await c.message.edit_text(text, reply_markup=kb(rows))
    await c.answer()


@dp.callback_query(F.data.startswith("rr:"))
async def refund_req(c: CallbackQuery):
    l = lang(c.from_user.id)
    oid = c.data[3:]
    DB.execute("UPDATE orders SET status='refund' WHERE id=? AND user_id=? AND status='paid'", (oid, c.from_user.id))
    DB.commit()
    await to_admins(f"Refund request, order {oid}, user {c.from_user.id} (@{c.from_user.username}). Reply to this message to answer.", c.from_user.id)
    await c.message.answer(t("refund_sent", l, oid=oid))
    await c.answer()


@dp.callback_query(F.data == "orders")
async def orders(c: CallbackQuery):
    l = lang(c.from_user.id)
    rows = DB.execute("SELECT id, product_id, status FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10", (c.from_user.id,)).fetchall()
    text = "\n".join(t("order_line", l, oid=r[0], name=name(PRODUCTS[r[1]], l), status=t("st_" + r[2], l)) for r in rows) or t("no_orders", l)
    await c.message.edit_text(text, reply_markup=kb([home_row(l)]))
    await c.answer()


async def to_admins(text, user_id, source: Message = None, markup=None):
    for a in ADMINS:
        sent = await bot.send_message(a, text, reply_markup=markup)
        DB.execute("INSERT OR REPLACE INTO relay VALUES(?,?,?)", (sent.message_id, a, user_id))
        if source is not None:
            fwd = await source.forward(a)
            DB.execute("INSERT OR REPLACE INTO relay VALUES(?,?,?)", (fwd.message_id, a, user_id))
    DB.commit()


@dp.callback_query(F.data.startswith(("ok:", "no:")))
async def decide(c: CallbackQuery):
    if c.from_user.id not in ADMINS:
        await c.answer()
        return
    act, oid = c.data.split(":")
    o = DB.execute("SELECT user_id, product_id FROM orders WHERE id=?", (oid,)).fetchone()
    if not o:
        await c.answer("unknown order")
        return
    uid, pid = o
    l = lang(uid)
    if act == "no":
        DB.execute("UPDATE orders SET status='rejected' WHERE id=?", (oid,))
        await bot.send_message(uid, t("rejected", l, oid=oid))
    else:
        DB.execute("UPDATE orders SET status='paid' WHERE id=?", (oid,))
        d = PRODUCTS[pid].get("delivery", {})
        if d.get("file_id"):
            await bot.send_message(uid, t("delivered", l, oid=oid))
            await bot.send_document(uid, d["file_id"])
        elif d.get("url"):
            await bot.send_message(uid, t("delivered", l, oid=oid) + "\n" + d["url"])
        else:
            await bot.send_message(uid, t("delivery_pending", l, oid=oid))
    DB.commit()
    await c.message.edit_text(c.message.text + f"\n=> {act} by {c.from_user.id}")
    await c.answer()


@dp.message(Command("orders"))
async def admin_orders(m: Message):
    if m.from_user.id not in ADMINS:
        return
    rows = DB.execute("SELECT id, user_id, product_id, status FROM orders WHERE status IN ('proof','refund') ORDER BY id").fetchall()
    await m.answer("\n".join(f"#{r[0]} user {r[1]} {r[2]} {r[3]}" for r in rows) or "nothing pending")


@dp.message()
async def any_message(m: Message):
    uid = m.from_user.id
    if uid in ADMINS:
        if m.reply_to_message:
            r = DB.execute("SELECT user_id FROM relay WHERE admin_msg_id=? AND admin_id=?", (m.reply_to_message.message_id, uid)).fetchone()
            if r:
                await m.copy_to(r[0])
        return
    l = lang(uid)
    state, ctx = get_state(uid)
    if state == "proof" and ctx:
        DB.execute("UPDATE orders SET status='proof' WHERE id=? AND user_id=?", (ctx, uid))
        DB.commit()
        o = DB.execute("SELECT product_id, price, method FROM orders WHERE id=?", (ctx,)).fetchone()
        info = f"Order {ctx}: {name(PRODUCTS[o[0]], 'en')}, {o[1]} {CAT.get('currency') or ''}, via {o[2]}, user {uid} (@{m.from_user.username})"
        await to_admins(info, uid, source=m, markup=kb([[btn("Approve", f"ok:{ctx}"), btn("Reject", f"no:{ctx}")]]))
        set_user(uid, state=None, ctx=None)
        await m.answer(t("proof_received", l, oid=ctx), reply_markup=kb([home_row(l)]))
    elif state == "support":
        await to_admins(f"Support message from user {uid} (@{m.from_user.username}). Reply to this message to answer.", uid, source=m)
        await m.answer(t("support_sent", l), reply_markup=kb([home_row(l)]))
    else:
        await m.answer(t("welcome", l), reply_markup=main_menu(l))


async def main():
    global bot
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise SystemExit("Set BOT_TOKEN in the environment (from @BotFather). Never put it in the code or in chat.")
    if not ADMINS:
        logging.warning("ADMIN_IDS is empty: payments cannot be approved.")
    bot = Bot(token)
    from aiohttp import web, ClientSession
    async def health(_):
        return web.Response(text="ok")
    app = web.Application(); app.router.add_get("/", health)
    runner = web.AppRunner(app); await runner.setup()
    port = int(os.environ.get("PORT", "10000"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    url = os.environ.get("RENDER_EXTERNAL_URL")
    async def keepalive():
        # a free web host sleeps without inbound requests; ping our own public URL every 10 minutes
        while url:
            await asyncio.sleep(600)
            try:
                async with ClientSession() as s_:
                    await s_.get(url, timeout=20)
            except Exception as e:
                logging.warning("keepalive failed: %s", e)
    asyncio.create_task(keepalive())
    run_s = int(os.environ.get("RUN_SECONDS", "0"))
    try:
        if run_s:
            # scheduled-runner mode: poll for a fixed window, then exit cleanly; Telegram keeps unconfirmed updates for the next run
            await asyncio.wait_for(dp.start_polling(bot, handle_signals=False), run_s)
        else:
            await dp.start_polling(bot)
    except asyncio.TimeoutError:
        logging.info("run window over, exiting")
    finally:
        await bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
