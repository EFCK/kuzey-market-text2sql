"""Web sayfası: aynı soru-cevap akışı, tarayıcıda ve birden çok sohbetle.

Sayfa Gradio ile kurulur ve yalnızca bu bilgisayardan açılır. Sorular birbirinden bağımsızdır: model önceki soruları
görmez. Tek istisna netleştirme sorusudur, ondan sonraki mesaj onun cevabı sayılır.
"""

import argparse
import html
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import gradio as gr
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from text2sql.cli import CliError, Parser, answer, check_targets, json_rows, load_catalog, load_model, run_safely
from text2sql.cli import screen, today, warn
from text2sql.config import DEFAULT_MODE
from text2sql.llm import Model
# Netleştirme cevabındaki numaralar terminaldekiyle aynı kurala göre okunur.
from text2sql.pipeline import Deps, Reply, _chosen, _is_wrong_number

USAGE = """
  python web.py --db VERITABANI [--port PORT]"""
EXAMPLES = [
    "2025 yılının toplam cirosu ne kadar?",
    "En çok satan 5 ürün hangisi?",
    "2025 yılında aylara göre ciro nasıl dağıldı?",
    "En çok iade edilen kategori hangisi?",
    "Hiç sipariş vermemiş kaç müşterimiz var?",
    # Zor sorular. İlk ikisi ölçüm setindedir (S22 ve S25), üçüncüsü değildir.
    "2025'te ciro hangi ayda bir önceki aya göre TL olarak en sert düştü?",
    "2025'te satılan adede göre iade edilen adet yüzdesi en yüksek 3 kategori hangisi? Yüzdeleri de yaz.",
    "Temmuz ayında en çok satılan üründen ne kadar net ciro elde edildi?",
]
NEW_CHAT = "Yeni sohbet"
WAITING = "Cevap hazırlanıyor…"
NO_SQL = "Bu cevap için SQL çalıştırılmadı."
TITLE_CHARS = 40       # sohbet listesindeki başlığın uzunluğu
PARALLEL_QUESTIONS = 4  # aynı anda cevaplanan en fazla soru, bütün sekmeler için


@dataclass
class Chat:
    title: str = NEW_CHAT
    messages: list[dict] = field(default_factory=list)
    clarification: tuple[str, str] | None = None  # (soru, sorulan netleştirme). Son cevap netleştirme değilse None
    waiting: bool = False


@dataclass
class Session:
    """Bir tarayıcı sekmesi. Gradio her sekmeye bunun ayrı bir kopyasını verir."""
    chats: list[Chat] = field(default_factory=lambda: [Chat()])
    current: int = 0  # açık sohbetin sırası


# --- Soru ve cevap ---

def ask(question: str, deps: Deps) -> tuple[Reply, float]:
    """Soruyu ask.py ile aynı yoldan cevaplar ve günlüğe yazar. Geçen süreyi de döndürür."""
    started = time.monotonic()
    reply = answer(None, question, replace(deps, today=today()))  # sunucu günlerce açık kalabilir
    if reply.error:
        warn(f"Teknik neden: {reply.error}")  # sayfada değil, sunucunun terminalinde görünür
    return reply, time.monotonic() - started


def cost(reply: Reply) -> float | None:
    """Tahmini tutar. Hiç çağrı yoksa ya da bir çağrının tutarı bilinmiyorsa None."""
    costs = [usage.cost_usd for usage in reply.usages]
    return None if not costs or None in costs else sum(costs)


def _plain(text: str) -> str:
    """Metni sayfada olduğu gibi gösterir. Gradio, `render_markdown=False` iken bile HTML etiketlerini çalıştırır.

    Metinde veritabanından ya da modelden gelen `<img src=...>` olabilir. Bu yüzden `<`, `>` ve `&` burada kaçırılır.
    """
    return html.escape(screen(text), quote=False)


def _answer_messages(reply: Reply, seconds: float) -> list[dict]:
    """Önce cevap ve varsayımlar, sonra kapalı duran SQL bölümü."""
    price = cost(reply)
    note = f"{seconds:.1f} sn" + ("" if price is None else f" · yaklaşık {price:.4f} $")
    details = {"title": "SQL" if reply.sql else "Ayrıntı", "log": note.replace(".", ","), "status": "done"}
    return [{"role": "assistant", "content": _plain(reply.text)},
            {"role": "assistant", "content": _plain(reply.sql or NO_SQL), "metadata": details}]


def _split_clarification(text: str) -> tuple[str, list[str]]:
    """`reply.clarification_text` metnini soruya ve seçeneklere ayırır. Her seçenek "1) Ciro" gibi bir satırdır."""
    asked, *lines = text.splitlines()
    return asked, [line.split(") ", 1)[1] for line in lines]


def _join_clarification(question: str, clarification: str, reply: str) -> str:
    """Netleştirme cevabını soruya ekler. Metnin biçimi pipeline._ask ile aynıdır."""
    asked, options = _split_clarification(clarification)
    choice = _chosen(reply, options)
    meaning = reply if choice is None else options[choice]
    return f"{question} Netleştirme sorusu: {asked} Cevap: {meaning}"


# --- Sohbetler ---

def show(session: Session) -> tuple[list[dict], dict]:
    """Açık sohbetin mesajları ve sohbet listesi. En yeni sohbet üsttedir."""
    chat = session.chats[session.current]
    messages = chat.messages + ([{"role": "assistant", "content": WAITING}] if chat.waiting else [])
    choices = [(chat.title, number) for number, chat in enumerate(session.chats)]
    return messages, gr.update(choices=choices[::-1], value=session.current)


def new_chat(session: Session):
    if session.chats[-1].messages:  # boş bir sohbet zaten varsa o açılır
        session.chats.append(Chat())
    return open_chat(len(session.chats) - 1, session)


def open_chat(number: int, session: Session):
    session.current = number
    return show(session)


def clear_chat(session: Session):
    """Çöp kutusu düğmesi: açık sohbeti siler, yerine boş bir sohbet koyar. Diğer sohbetlerin sırası değişmez."""
    session.chats[session.current] = Chat()
    return show(session)


def send(text: str, session: Session, deps: Deps):
    """Mesajı açık sohbete ekler ve cevaplar. Önce bekleme mesajını, sonra cevabı gösterir.

    Kullanıcı beklerken başka sohbete geçebilir. Bu yüzden cevap `chat` içine yazılır, ekranda ise o anda açık olan
    sohbet gösterilir. `gr.skip()`, yazı kutusuna dokunmaz.
    """
    chat = session.chats[session.current]
    problem = None
    if chat.waiting:
        problem = "Önce bu sohbetteki sorunun cevabını bekleyin."
    elif chat.clarification and _is_wrong_number(text.strip(), _split_clarification(chat.clarification[1])[1]):
        problem = "Listede bu numara yok. Bir seçeneğin numarasını ya da kendi cevabınızı yazın."
    if problem:
        gr.Info(problem)
    if problem or not text.strip():
        yield gr.skip(), *show(session)
        return

    question = _join_clarification(*chat.clarification, text.strip()) if chat.clarification else text
    if not chat.messages:
        title = screen(text).strip()
        chat.title = title[:TITLE_CHARS] + ("…" if len(title) > TITLE_CHARS else "")
    chat.messages.append({"role": "user", "content": _plain(text)})
    chat.waiting = True
    yield "", *show(session)

    reply, seconds = ask(question, deps)
    chat.messages += _answer_messages(reply, seconds)
    chat.clarification = (question, reply.text) if reply.kind == "clarify" else None
    chat.waiting = False
    yield gr.skip(), *show(session)


def fill_box(event: gr.EventData) -> str:
    """Tıklanan örnek soruyu yazı kutusuna koyar. Soru ücretli olduğu için kendiliğinden gönderilmez."""
    return event.value["text"]


# --- Sayfa ---

# Yazı tipleri bilgisayarın kendi yazı tipleridir, internetten yüklenmez.
THEME = gr.themes.Soft(primary_hue="teal", secondary_hue="teal", neutral_hue="slate",
                       font=["system-ui", "sans-serif"], font_mono=["ui-monospace", "monospace"]).set(
    # Açık temada kutular beyaz zemin üstünde kenarlıksız görünmüyor.
    block_border_width="1px", input_border_width="1px", input_border_color="*border_color_primary")
# Sohbet listesi alt alta dizilir ve uzarsa kayar. Notlar küçük yazılır.
CSS = """
#sohbetler .wrap { flex-direction: column; flex-wrap: nowrap; max-height: 40vh; overflow-y: auto; }
#sohbetler label { width: 100%; }
#sohbetler input { display: none; }
.not p { font-size: 0.8rem; opacity: 0.75; }
"""


def build_page(deps: Deps) -> gr.Blocks:
    def send_message(text: str, session: Session):
        yield from send(text, session, deps)

    def api(question: str) -> dict:
        """Türkçe bir soruyu cevaplar. Her çağrı ücretlidir ve önceki sorulardan bağımsızdır."""
        reply, seconds = ask(question, deps)
        return {"kind": reply.kind, "answer": reply.text, "sql": reply.sql, "rows": json_rows(reply.rows),
                "seconds": round(seconds, 2), "cost_usd": cost(reply)}

    with gr.Blocks(title="Kuzey Market", analytics_enabled=False, fill_height=True) as page:
        session = gr.State(Session())
        with gr.Row(scale=1):  # dar ekranda iki sütun alt alta gelir
            with gr.Column(scale=1, min_width=240):
                gr.Markdown("## Kuzey Market\nVeriye Türkçe soru sorun.")
                new_button = gr.Button("+ Yeni sohbet")
                chat_list = gr.Radio([(NEW_CHAT, 0)], value=0, show_label=False, container=False, elem_id="sohbetler")
                gr.Markdown("Sohbetler kaydedilmez, sayfa yenilenince silinir.", elem_classes="not")
            with gr.Column(scale=4, min_width=320):
                chatbot = gr.Chatbot(render_markdown=False, show_label=False, buttons=[], latex_delimiters=[], scale=1,
                                     min_height=420,
                                     placeholder="### Ne öğrenmek istersiniz?\nBir örnek seçin ya da sorunuzu yazın.",
                                     examples=[{"text": question} for question in EXAMPLES])
                box = gr.Textbox(show_label=False, container=False, placeholder="Sorunuzu yazın", submit_btn=True,
                                 autofocus=True)
                gr.Markdown("Her soru bağımsızdır, önceki sorular hatırlanmaz. Sorular ücretli bir yapay zekâ API'sine "
                            "gönderilir.", elem_classes="not")

        # "private": bu olaylar yalnızca sayfa içindir, API'de görünmez.
        view = [chatbot, chat_list]
        box.submit(send_message, [box, session], [box, *view], trigger_mode="multiple", show_progress="hidden",
                   concurrency_limit=PARALLEL_QUESTIONS, api_visibility="private")
        new_button.click(new_chat, session, view, show_progress="hidden", api_visibility="private")
        chat_list.input(open_chat, [chat_list, session], view, show_progress="hidden", api_visibility="private")
        chatbot.clear(clear_chat, session, view, show_progress="hidden", api_visibility="private")
        chatbot.example_select(fill_box, None, box, show_progress="hidden", api_visibility="private")
        gr.api(api, api_name="ask", concurrency_limit=PARALLEL_QUESTIONS)
    return page


def launch(page: gr.Blocks, port: int | None) -> None:
    """Sunucuyu yalnızca bu bilgisayara açar ve beklemeden döner. Port verilmezse 7860'tan başlayarak boş olan seçilir."""
    # Başka bir site, kendi adını bu bilgisayara yönlendirip (DNS rebinding) sayfayı kullanamasın diye adrese de bakılır.
    own_address = Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    page.launch(server_name="127.0.0.1", server_port=port, share=False, prevent_thread_lock=True, quiet=True,
                run_history=False, enable_monitoring=False, mcp_server=False, ssr_mode=False, pwa=False,
                allowed_paths=[], theme=THEME, css=CSS, footer_links=["api"],
                app_kwargs={"middleware": [own_address]})


# --- Başlatma ---

def _parse(argv: list[str]) -> argparse.Namespace:
    parser = Parser(prog="web.py", usage=USAGE, description="Soru-cevap sayfasını tarayıcı için açar.")
    parser.add_argument("--db", type=Path, required=True, help="SQLite veritabanı dosyası")
    parser.add_argument("--port", type=int, help="sayfanın portu")
    parser.set_defaults(batch=None, out=None)  # check_targets bu iki alana da bakar, web sayfasında yoklar
    args = parser.parse_args(argv)
    if args.port is not None and not 0 < args.port < 65536:
        parser.error("--port 1 ile 65535 arasında olmalı.")
    return args


def _run(argv: list[str], model: Model | None) -> int:
    args = _parse(argv)
    check_targets(args)
    model = model or load_model()
    page = build_page(Deps(args.db, load_catalog(args.db), model, today(), DEFAULT_MODE))
    try:
        launch(page, args.port)
    except OSError as error:
        raise CliError(f"Sayfa açılamadı. Port kullanımda olabilir: {args.port or 'boş port bulunamadı'}") from error
    print(f"Sohbet sayfası: {page.local_url}\nDurdurmak için Ctrl-C'ye basın.", flush=True)
    page.block_thread()
    return 0


def main(argv: list[str], model: Model | None = None) -> int:
    """Sayfayı açar ve çıkış kodunu döndürür. `model` verilmezse Anthropic API kullanılır."""
    return run_safely(_run, argv, model)
