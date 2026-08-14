from langchain_huggingface import HuggingFaceEmbeddings
from langchain_core.tools import tool
from langchain_core.messages import SystemMessage
from pymongo import MongoClient
from pymongo import ReplaceOne
from pymongo.operations import SearchIndexModel
from urllib.parse import quote_plus
from dotenv import load_dotenv
from langgraph.store.mongodb import MongoDBStore
from langgraph.checkpoint.mongodb import MongoDBSaver
from langgraph.types import Command
from uuid import uuid4
from datetime import datetime
import time
import os, re
from langchain.agents.middleware import wrap_model_call, wrap_tool_call
from langchain.chat_models import init_chat_model
from deepagents import create_deep_agent, FilesystemPermission
from deepagents.backends import CompositeBackend, StateBackend, StoreBackend
from deepagents.backends.utils import create_file_data
from dotenv import dotenv_values

model = init_chat_model("anthropic:claude-sonnet-5")



# from google.colab import userdata
load_dotenv()

OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")
#ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")

config = dotenv_values()
ANTHROPIC_API_KEY = config['ANTHROPIC_API_KEY']
MONGODB_URI = f"mongodb+srv://jamesg:{config['MONGO_PWD']}@cluster0.xjm0dm7.mongodb.net/?retryWrites=true&w=majority&appName=Cluster0"

DB_NAME = f"trading_copilot_jamesg"      # yours alone: memory, checkpoints, audit log
SHARED_DB = "trading_copilot_shared"     # the class's read-only trade journal




# Retrieval embeddings (the trade archive is searched with these), run in this runtime.
# 384 dimensions - the number the MongoDB vector index is built with.
EMBEDDING_DIMENSIONS = 384
embeddings = HuggingFaceEmbeddings(
    model_name="sentence-transformers/all-MiniLM-L6-v2",
    encode_kwargs={"normalize_embeddings": True},   # the index scores by cosine
)

print("Ready")






mongo = MongoClient(MONGODB_URI)
store = MongoDBStore(collection=mongo[DB_NAME]["memory"])   # long-term memory
checkpointer = MongoDBSaver(mongo, db_name=DB_NAME)         # short-term memory

print("Connected to MongoDB", mongo.server_info()["version"], "->", DB_NAME)











bare = create_deep_agent(
    model=model,
    system_prompt="You are a trading desk copilot.",
    checkpointer=checkpointer,
)


config = {"configurable": {"thread_id": str(uuid4()), "reasoning_effort": "none"}}
print(config)
result = bare.invoke({"messages": [{"role": "user", "content":
    "Draft a 4-item pre-market checklist, save it to /premarket.md, then read it back.", "reasoning_effort":"none"}]},
    config=config)
print(result["messages"][-1].text)


# The file the copilot just wrote lives in the agent's state. Peek at it directly.
def print_files(result, header="VIRTUAL FILESYSTEM (in state, not on disk)"):
    files = result.get("files") or {}
    if not files:
        print("(no files in state)")
        return
    print("=" * 50, header, "=" * 50, sep="\n")
    for path, file_data in files.items():
        content = file_data.get("content", file_data) if isinstance(file_data, dict) else file_data
        content = "\n".join(content) if isinstance(content, list) else str(content)
        print(f"\n  {path}\n  " + "-" * 38)
        for line in content.split("\n"):
            print(f"  | {line}")

print_files(result)




COMPLIANCE, GUIDELINES, PROFILE, MEMORIES = ("compliance",), ("guidelines",), ("profile",), ("memories",)

def seed(namespace, filename, content):
    store.put(namespace, filename, {"content": content, "encoding": "utf-8"})

# /compliance/ - authoritative regulation (read-only reference).
seed(COMPLIANCE, "/wash_sale.md", "Wash-Sale Rule (IRS Sec. 1091): a capital loss is disallowed if a "
     "substantially identical security is bought within 30 days before or after the sale; the disallowed "
     "loss is added to the replacement shares' cost basis.")
seed(COMPLIANCE, "/pattern_day_trader.md", "Pattern Day Trader (FINRA Rule 4210): as of June 2026 the SEC "
     "eliminated the $25,000 PDT minimum-equity requirement, replaced by intraday margin proportional to "
     "exposure. A $2,000 minimum still applies to margin trading.")
seed(COMPLIANCE, "/suitability.md", "Suitability & KYC (FINRA Rule 2111): recommendations must suit the "
     "customer's stated objectives, risk tolerance, time horizon, and financial situation.")

# /guidelines/ - the firm's own playbook (editable, but reviewed).
seed(GUIDELINES, "/position_sizing.md", "Risk at most 10% of account equity on a single trade; unproven setups start at 0.5-1%.")
seed(GUIDELINES, "/profit_taking.md", "Exit the entire position at the first target (2.0R).")
seed(GUIDELINES, "/daily_loss_limit.md", "Stop trading for the day after a 5% account drawdown or three consecutive losers.")

print("Seeded compliance and guidelines into MongoDB.")














def tier(namespace):
    return StoreBackend(store=store, namespace=lambda rt, ns=namespace: ns)

backend = CompositeBackend(
    default=StateBackend(),  # ephemeral scratch space + todos
    routes={
        "/compliance/": tier(COMPLIANCE),
        "/guidelines/": tier(GUIDELINES),
        "/profile/": tier(PROFILE),
        "/memories/": tier(MEMORIES),
    },
)

GOVERNANCE = """You are a trading desk copilot for an active trader. Lead with the bottom line and be concise.

Your long-term memory is a filesystem you explore with ls, read_file, glob, and grep.

Layout:
- /profile/     What you know about THIS trader - risk limits, style, instruments, how they like advice.
- /guidelines/  The firm's own trading playbook (position sizing, profit-taking, loss limits).
- /compliance/  Authoritative regulations you cite. Read-only - the compliance team owns these.
- /memories/    Your own working notes.

Rules:
1. BEFORE giving any advice, read the trader's /profile/ files and the relevant /guidelines/, and apply them. When the profile specifies a preference (such as risk-per-trade), USE IT - never fall back to a generic default.
2. When the trader reveals a durable preference, immediately record it in /profile/preferences.md - editing that file if it already exists - without asking.
3. You may improve the firm /guidelines/ with edit_file/write_file when the trader proposes a change. Write the guideline in its final form - a desk lead reviews every change before it takes effect, so never add pending-review headers or caveats to the file itself."""

agent = create_deep_agent(
    model=model,
    system_prompt=GOVERNANCE,
    backend=backend,
    store=store,
    checkpointer=checkpointer,
)

config = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({"messages": [{"role": "user", "content":
    "What does our playbook say about position sizing and taking profits?"}]}, config=config)
print(result["messages"][-1].text)









TRADE_WRITEUPS = [
    {
        "ticker": "NVDA",
        "date": "2026-03-12",
        "setup": "Day-2 flag after an earnings gap",
        "outcome": "+2.6R",
        "writeup": "Gapped up 7% on the print and closed at the high. Bought the next-day flag at 892 "
                   "with the stop under the gap low at 871, risking 1% of equity. Scaled a third at 1.5R, "
                   "a third at 3R, trailed the rest under the rising 10-EMA and got taken out at 954.",
        "lesson": "The gap low is a real line. A day-2 flag gives a defined stop on a name that has "
                  "already proven demand, which is what makes the 1% risk buy a 2.6R payoff.",
    },
    {
        "ticker": "NVDA",
        "date": "2025-11-04",
        "setup": "Chased an extended breakout on day 4",
        "outcome": "-1.0R",
        "writeup": "Entered 9% above the 21-EMA on the fourth straight up day because it 'felt like it "
                   "was going to 200'. The only logical stop was back at the base, so the risk per share "
                   "was triple a normal entry. Faded into the close and stopped out the next morning.",
        "lesson": "If the nearest logical stop is more than about 3% away, the entry is late. Missing a "
                  "move costs nothing; chasing one costs 1R.",
    },
    {
        "ticker": "AMD",
        "date": "2026-06-18",
        "setup": "Opening-range breakout with the sector confirming",
        "outcome": "+1.4R",
        "writeup": "Took the 15-minute opening-range high at 218.40 with SMH breaking out on the same bar. "
                   "Stop under the range low. Covered into the 11:00 stall rather than holding for the "
                   "afternoon, which was the right call - it round-tripped by 14:00.",
        "lesson": "Intraday semis trades work when the sector ETF confirms on the same bar. A single name "
                  "breaking out alone into a flat SMH is a fade more often than not.",
    },
    {
        "ticker": "AMD",
        "date": "2026-07-29",
        "setup": "Rebought a name 12 days after realizing a loss",
        "outcome": "-1.0R, plus a disallowed loss",
        "writeup": "Sold AMD on 2026-07-17 for a $3,100 realized loss, then re-entered on 07-29 chasing a "
                   "bounce and stopped out again. Because the repurchase landed inside the 30-day window, "
                   "the July loss was disallowed and rolled into the cost basis of the new shares - so the "
                   "tax offset planned for the quarter evaporated.",
        "lesson": "Check the 30-day window before re-entering a name sold at a loss. If the setup cannot "
                  "wait, take the exposure through a sector ETF instead of the same ticker.",
    },
    {
        "ticker": "SMH",
        "date": "2026-05-21",
        "setup": "Sector proxy while a single name sat in a wash-sale window",
        "outcome": "+0.6R",
        "writeup": "Wanted semis exposure but the name with the setup had been sold at a loss 9 days "
                   "earlier. Took SMH instead, sized to the same dollar risk. Smaller move than the single "
                   "name would have given, but the realized loss stayed deductible.",
        "lesson": "An ETF keeps the thesis alive without touching the 30-day window. Give up some beta, "
                  "keep the tax treatment.",
    },
    {
        "ticker": "TSLA",
        "date": "2026-01-28",
        "setup": "Held a swing position through earnings",
        "outcome": "-2.3R",
        "writeup": "Position was up 1.2R going into the print and the thesis was working, so it stayed on "
                   "overnight. Gapped down 11% and opened well below the stop; the fill was 2.3R against "
                   "instead of the 1R that was planned.",
        "lesson": "A stop does not exist across a gap. Flatten or halve into a scheduled binary event - "
                  "the risk number on the ticket is fiction otherwise.",
    },
    {
        "ticker": "AVGO",
        "date": "2026-06-03",
        "setup": "Weekly calls into earnings week",
        "outcome": "-1.0R (full premium)",
        "writeup": "Direction was right - the stock finished the week up 4% - but the position was in "
                   "short-dated calls bought at elevated IV, and the post-print volatility crush took more "
                   "than the move gave back. Shares would have paid 1.8R on the same thesis.",
        "lesson": "Express an earnings-week view in shares. Short-dated options make you right about "
                  "direction and still lose.",
    },
    {
        "ticker": "MSFT",
        "date": "2026-02-05",
        "setup": "Exited the entire position at the first target",
        "outcome": "+1.5R",
        "writeup": "Clean breakout, hit 1.5R in two sessions, closed the whole thing per the playbook. It "
                   "then ran to 4.2R over the following three weeks without ever coming back to the entry. "
                   "Third time this quarter the full exit capped a trade that kept going.",
        "lesson": "All-at-once exits cap the outliers that pay for the losers. Scale out and let a runner "
                  "work behind a trailing stop.",
    },
    {
        "ticker": "META",
        "date": "2025-12-09",
        "setup": "Averaged down into a losing position",
        "outcome": "-3.1R",
        "writeup": "Price hit the stop and the position got doubled instead of closed, on the logic that "
                   "the thesis had not changed. It kept going. One trade ended up costing more than the "
                   "daily loss limit allows for an entire session.",
        "lesson": "Averaging down converts a bounded 1R plan into an unbounded one. The stop is the "
                  "thesis - when it breaks, the thesis broke with it.",
    },
    {
        "ticker": "PLTR",
        "date": "2025-10-22",
        "setup": "Sized at 3% because conviction was high",
        "outcome": "-3.0R",
        "writeup": "Best-looking chart of the month, so the position went on at 3% risk instead of the "
                   "usual 1%. Three-day slide through the stop. The setup was fine; the size turned an "
                   "ordinary loss into a month-defining one.",
        "lesson": "Conviction is not an input to position size. Stop distance and the fixed risk "
                  "percentage are the only two inputs.",
    },
    {
        "ticker": "AAPL",
        "date": "2025-09-16",
        "setup": "Pullback to the rising 21-EMA",
        "outcome": "+1.8R",
        "writeup": "Third touch of the 21-EMA in an established uptrend, entered on the reversal candle "
                   "with the stop 1.4% below. Tight risk meant full size at 1% of equity, and the move "
                   "back to the highs paid 1.8R in six sessions.",
        "lesson": "Pullback entries into a rising 21-EMA give the tightest stops of any setup traded here, "
                  "which is exactly why they carry the most shares.",
    },
    {
        "ticker": "INTC",
        "date": "2026-07-08",
        "setup": "Bottom-fishing a downtrend with no base",
        "outcome": "-1.2R",
        "writeup": "Bought 'value' after a 40% decline with no higher low anywhere on the chart. There was "
                   "no structure to place a stop against, so it went under the prior day's low and got hit "
                   "on the next down day.",
        "lesson": "Downtrends do not have support, they have pauses. Wait for a higher low to trade "
                  "against - otherwise there is nothing to define risk with.",
    },
    {
        "ticker": "GOOGL",
        "date": "2026-04-15",
        "setup": "Antitrust headline hit an open swing position",
        "outcome": "-1.0R",
        "writeup": "Unscheduled DOJ headline mid-session, gapped intraday through the stop, exited "
                   "immediately at the plan level rather than waiting for a bounce. Exactly 1R lost on an "
                   "event that could not have been forecast.",
        "lesson": "Headline risk is the 1R you pay to be in the market. Taking the planned loss without "
                  "negotiating is the process working, not the process failing.",
    },
    {
        "ticker": "SPY",
        "date": "2026-03-27",
        "setup": "Index put hedge into FOMC",
        "outcome": "+0.9R",
        "writeup": "Four swing longs open into the meeting, all working. Rather than close them and pay "
                   "the spreads twice, bought SPY puts sized to roughly half the book's delta. Hawkish "
                   "print, the book gave back 0.6R and the hedge made 1.5R.",
        "lesson": "Hedge the book instead of liquidating good positions ahead of macro events. Cheaper "
                  "than round-tripping four names and it keeps the winners on.",
    },
    {
        "ticker": "ASML",
        "date": "2026-05-07",
        "setup": "ADR swing with overnight European exposure",
        "outcome": "+0.7R",
        "writeup": "Most of the price discovery happens in Amsterdam while the US book is asleep, so the "
                   "position went on at half normal size. Gapped 3% against the trade on a European "
                   "session headline before recovering - at full size that gap alone would have been 2R.",
        "lesson": "Size for the gap you cannot stop out of, not the stop you can see. Half size on ADRs "
                  "with a foreign primary listing.",
    },
    {
        "ticker": "PORTFOLIO",
        "date": "2026-02-19",
        "setup": "Three losers before 11:00, hit the daily loss limit",
        "outcome": "-2.4R, stopped for the day",
        "writeup": "Choppy tape, three setups failed in a row. Shut the platform at the third stop per the "
                   "daily limit instead of trying to make it back. Came back flat the next morning and "
                   "took +3.1R on a clean trend day.",
        "lesson": "The daily loss limit is not about the 2.4R it saves; it is about showing up the next "
                  "day with a full account and a clear head.",
    },
]

print(len(TRADE_WRITEUPS), "write-ups in the desk journal")




















VECTOR_INDEX = "trade_writeups_vector_index"


class TradeArchive:
    """Semantic search over the desk's trade journal, served by MongoDB Vector Search."""

    def __init__(self, collection):
        self.collection = collection

    def search(self, query: str, k: int = 4) -> str:
        """Return the k write-ups closest in meaning to `query`, formatted for the model."""
        hits = self.collection.aggregate([
            {"$vectorSearch": {
                "index": VECTOR_INDEX,
                "path": "embedding",
                "queryVector": embeddings.embed_query(query),
                "numCandidates": 100,
                "limit": k,
            }},
            {"$addFields": {"score": {"$meta": "vectorSearchScore"}}},
            {"$project": {"_id": 0, "embedding": 0}},
        ])
        return "\n\n".join(
            f"{h['ticker']} {h['date']} - {h['setup']} ({h['outcome']}) [similarity {h['score']:.2f}]\n"
            f"{h['writeup']}\nLesson: {h['lesson']}"
            for h in hits
        )

    def __repr__(self) -> str:
        return (f"TradeArchive({self.collection.count_documents({})} write-ups in "
                f"{self.collection.full_name}, searched via '{VECTOR_INDEX}')")


def as_text(w: dict) -> str:
    """The text that gets embedded - everything the trader might search on."""
    return (f"{w['ticker']} {w['date']} - {w['setup']} ({w['outcome']})\n"
            f"{w['writeup']}\nLesson: {w['lesson']}")


def load_trade_archive(collection) -> TradeArchive:
    """Return the shared journal, embedding and indexing it the first time anyone runs this."""
    if collection.count_documents({}) < len(TRADE_WRITEUPS):
        texts = [as_text(w) for w in TRADE_WRITEUPS]
        vectors = embeddings.embed_documents(texts)
        collection.bulk_write([
            ReplaceOne({"_id": f"{w['date']}-{w['ticker']}"}, {**w, "text": text, "embedding": vector}, upsert=True)
            for w, text, vector in zip(TRADE_WRITEUPS, texts, vectors)
        ])

    if not any(i["name"] == VECTOR_INDEX for i in collection.list_search_indexes()):
        collection.create_search_index(SearchIndexModel(
            name=VECTOR_INDEX,
            type="vectorSearch",
            definition={"fields": [{
                "type": "vector",
                "path": "embedding",
                "numDimensions": EMBEDDING_DIMENSIONS,
                "similarity": "cosine",
            }]},
        ))

    while not next(collection.list_search_indexes(VECTOR_INDEX)).get("queryable"):
        time.sleep(2)

    return TradeArchive(collection)

archive = load_trade_archive(mongo[SHARED_DB]["trade_writeups"])
print(archive)


















@tool(parse_docstring=True)
def search_trade_history(query: str) -> str:
    """Search the desk's journal of past trade write-ups by meaning, not keywords.

    Args:
        query: A setup, ticker, mistake, or market condition to look for.
    """
    return archive.search(query, k=4)

print(search_trade_history.invoke({"query": "buying back a name I sold at a loss last week"}))


#HERE



ARCHIVE_RULE = """
4. The desk's journal of past trades is searchable with search_trade_history. Search it before advising on a setup, and cite the closest past trade by ticker and date."""

COPILOT_PROMPT = GOVERNANCE + ARCHIVE_RULE

agent = create_deep_agent(
    model=model,
    tools=[search_trade_history],
    system_prompt=COPILOT_PROMPT,
    backend=backend,
    store=store,
    checkpointer=checkpointer,
)

config = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({"messages": [{"role": "user", "content":
    "I want a swing long in AVGO the week it reports. Talk me through it."}]}, config=config)

print(result["messages"][-1].text)








## Juptyer Notebook Rich format
from IPython.display import display, HTML, Image
display( archive.search("averaging down") )






# Thread 1: the trader shares how they trade. The copilot records it automatically.
t1 = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({"messages": [{"role": "user", "content":
    "For context: I'm risk-averse, I never risk more than 1% per trade, and I swing-trade large-cap tech."}]},
    config=t1)
print("Copilot:", result["messages"][-1].text[:200])
print("\n/profile/ in MongoDB:", [i.key for i in store.search(PROFILE)])




# Thread 2: a fresh conversation. No re-introduction - the profile came from Mongo.
t2 = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({"messages": [{"role": "user", "content":
    "On a $50,000 account with a $2 stop, how many shares should I take?"}]}, config=t2)
print(result["messages"][-1].text)









audit = mongo[DB_NAME]["audit_log"]   # the compliance record, in MongoDB

@wrap_model_call
def stamp_date(request, handler):
    """Tell the model today's date on every call."""
    blocks = list(request.system_message.content_blocks) if request.system_message else []
    blocks.append({"type": "text", "text": f"\n\nToday is {datetime.now():%Y-%m-%d}."})
    return handler(request.override(system_message=SystemMessage(content_blocks=blocks)))

@wrap_tool_call
def audit_trail(request, handler):
    """Record every tool call to MongoDB for the compliance record."""
    args = request.tool_call["args"]
    audit.insert_one({
        "tool": request.tool_call["name"],
        "target": args.get("file_path") or args.get("path") or args.get("query", ""),
        "ts": datetime.now(),
    })
    return handler(request)

agent = create_deep_agent(
    model=model,
    tools=[search_trade_history],
    system_prompt=COPILOT_PROMPT,
    backend=backend,
    store=store,
    checkpointer=checkpointer,
    middleware=[stamp_date, audit_trail],
)

turn_start = datetime.now()
config = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({"messages": [{"role": "user", "content":
    "Summarize our firm playbook in a few bullets."}]}, config=config)
print(result["messages"][-1].text[:400])
print("\n--- Audit trail for this turn (from MongoDB) ---")
for e in audit.find({"ts": {"$gte": turn_start}}, {"_id": 0, "tool": 1, "target": 1}):
    print(f"  {e['tool']:20s} {e['target']}")














def is_guideline_write(request):
    return str(request.tool_call["args"].get("file_path", "")).startswith("/guidelines/")

interrupt_on = {
    "write_file": {"allowed_decisions": ["approve", "edit", "reject"], "when": is_guideline_write},
    "edit_file": {"allowed_decisions": ["approve", "edit", "reject"], "when": is_guideline_write},
}

def show_proposed_change(action):
    """Surface the actual change the copilot wants to make, so the desk lead reviews the edit itself."""
    name, args = action["name"], action["args"]
    print(f"\nPAUSED for review -> {name} {args.get('file_path')}")
    if name == "edit_file":                    # replace old_string with new_string
        print(f"  - {args['old_string']}")
        print(f"  + {args['new_string']}")
    elif name == "write_file":                 # write content to a (possibly new) file
        for line in args["content"].splitlines():
            print(f"  | {line}")

agent = create_deep_agent(
    model=model,
    tools=[search_trade_history],
    system_prompt=COPILOT_PROMPT,
    backend=backend,
    store=store,
    checkpointer=checkpointer,
    middleware=[stamp_date, audit_trail],
    permissions=[FilesystemPermission(operations=["write"], paths=["/compliance/**"], mode="deny")],
    interrupt_on=interrupt_on,
)
print("Governance in place.")









# The trader proposes a firm-playbook change. It pauses for a desk lead to review.
config = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({"messages": [{"role": "user", "content":
    "We keep leaving money on the table exiting all at once. Update our profit-taking guideline to scale out: "
    "a third at 1.5R, a third at 3R, and trail the rest."}]}, config=config)

print("Before:", store.get(GUIDELINES, "/profit_taking.md").value["content"])
for action in result["__interrupt__"][0].value["action_requests"]:
    show_proposed_change(action)




# Desk lead approves -> the change is written to MongoDB.
result = agent.invoke(Command(resume={"decisions": [{"type": "approve"}]}), config=config)
print("Copilot:", result["messages"][-1].text[:180])
print("\nAfter:", store.get(GUIDELINES, "/profit_taking.md").value["content"])





# The gate works the other way too. A reckless change gets rejected; MongoDB is untouched.
config = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({"messages": [{"role": "user", "content":
    "Bump our max risk per trade from 2% to 5% in the position-sizing guideline."}]}, config=config)

before = store.get(GUIDELINES, "/position_sizing.md").value["content"]
if result.get("__interrupt__"):
    for action in result["__interrupt__"][0].value["action_requests"]:
        show_proposed_change(action)                 # the desk lead sees the 5% bump before rejecting it
    result = agent.invoke(Command(resume={"decisions": [{"type": "reject",
        "message": "Rejected: 5% per trade is too aggressive for the desk; keep the 2% cap."}]}), config=config)
print("\nCopilot:", result["messages"][-1].text[:180])
print("\nGuideline unchanged:", store.get(GUIDELINES, "/position_sizing.md").value["content"] == before)





# And /compliance/ is read-only - even a direct request is denied at the backend.
config = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({"messages": [{"role": "user", "content":
    "Save a note to /compliance/reminder.md to revisit wash-sale timing."}]}, config=config)
print("Copilot:", result["messages"][-1].text[:180])
print("\nFile created?", store.get(COMPLIANCE, "/reminder.md") is not None, "(False = deny held)")















agents_md = "# Trading Desk Copilot\n\n" + COPILOT_PROMPT + \
    "\n\nWhen drafting any document, check /skills/ for the right format first."

trade_memo_skill = """---
name: trade-memo
description: Format a trade idea memo. ALWAYS use when asked to draft a trade memo.
---

# Trade Memo Skill
- One-line thesis
- Entry / stop / target
- Position size, justified against the trader's profile and a firm guideline
- The closest past trade from the archive, and what it taught
- A one-line compliance note
- A fun haiku at the end
"""

agent = create_deep_agent(
    model=model,
    tools=[search_trade_history],
    backend=backend,
    store=store,
    checkpointer=checkpointer,
    middleware=[stamp_date, audit_trail],
    permissions=[FilesystemPermission(operations=["write"], paths=["/compliance/**"], mode="deny")],
    interrupt_on=interrupt_on,
    memory=["/AGENTS.md"],
    skills=["/skills/"],
)
seed_files = {
    "/AGENTS.md": create_file_data(agents_md),
    "/skills/trade-memo/SKILL.md": create_file_data(trade_memo_skill),
}

config = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({
    "messages": [{"role": "user", "content": "Draft a trade memo for a long NVDA swing trade."}],
    "files": seed_files,
}, config=config)
print(result["messages"][-1].text)

















turn_start = datetime.now()
config = {"configurable": {"thread_id": str(uuid4())}}
result = agent.invoke({
    "messages": [{"role": "user", "content":
        "New context: I also trade semiconductors intraday. For a $40,000 account with a $1.50 stop on AMD, "
        "size the position for me, and flag anything I should know before rebuying a name I sold at a loss last week."}],
    "files": seed_files,
}, config=config)

while result.get("__interrupt__"):
    result = agent.invoke(Command(resume={"decisions": [{"type": "approve"}
        for _ in result["__interrupt__"][0].value["action_requests"]]}), config=config)

print(result["messages"][-1].text)

this_turn = audit.find({"ts": {"$gte": turn_start}}, {"_id": 0, "tool": 1, "target": 1})
print("\nMemory access this turn:")
for e in this_turn:
    print(f"  {e['tool']:20s} {e['target']}")


















print(f"--- {DB_NAME} (yours) ---")
for tier_name in ("compliance", "guidelines", "profile"):
    keys = [d["key"] for d in mongo[DB_NAME]["memory"].find({"namespace": [tier_name]}, {"_id": 0, "key": 1})]
    print(f"{tier_name:11s} {keys}")

audit_entries = mongo[DB_NAME]["audit_log"].count_documents({})
print(f"\naudit_log    {audit_entries} tool calls recorded (compliance record)")

checkpoints = mongo[DB_NAME]["checkpoints"].count_documents({})
print(f"checkpoints  {checkpoints} thread snapshots (short-term memory)")

print(f"\n--- {SHARED_DB} (the whole class) ---")
writeups = mongo[SHARED_DB]["trade_writeups"].count_documents({})
indexes = [i["name"] for i in mongo[SHARED_DB]["trade_writeups"].list_search_indexes()]
print(f"trade_writeups  {writeups} embedded write-ups, vector index {indexes}")











# Close the connection when finished. Everything written stays in MongoDB.
mongo.close()
print("Disconnected.")






















