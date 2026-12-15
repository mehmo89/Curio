"""Magazine-style articles for YouTube videos.

The RSS feed of a YouTube channel only carries the title and a short description, so the
normal summary is thin. For recommended videos this service loads the transcript and asks
the LLM for an article in the style of a tech and expert magazine. The article is written
in the video's spoken language by default; English or German can be added on request and
is written from the transcript, not translated from the first article.
"""
import logging
import re
import socket
from typing import Optional, Tuple

import requests
import urllib3.util.connection as urllib3_conn
from openai import AsyncOpenAI
from sqlalchemy import or_
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from youtube_transcript_api import YouTubeTranscriptApi

from app.core.config import settings
from app.models.article import Article

logger = logging.getLogger(__name__)

# Some networks have broken IPv6 to YouTube and requests then hangs instead of falling back.
urllib3_conn.allowed_gai_family = lambda: socket.AF_INET

LANGUAGES = {"en": "English", "de": "German"}
MIN_SCORE = 0.6  # only recommended videos get an article (cost and waiting time)
MAX_TRANSCRIPT_CHARS = 60000  # about 15k tokens; longer talks are cut at the end


class _TimeoutSession(requests.Session):
    def request(self, *args, **kwargs):
        kwargs.setdefault("timeout", 20)
        return super().request(*args, **kwargs)


def youtube_id(link: str) -> Optional[str]:
    m = re.search(r"(?:youtube\.com/(?:watch\?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})", link or "")
    return m.group(1) if m else None


def default_lang(source_lang: Optional[str]) -> str:
    """The spoken language when it is English or German, else English."""
    return source_lang if source_lang in LANGUAGES else "en"


def _to_text(snippets) -> str:
    """Caption lines joined into paragraphs (new paragraph after a pause of more than 2 s)."""
    paras, cur, last_end = [], [], None
    for s in snippets:
        text = re.sub(r"\s+", " ", s["text"].replace("\n", " ")).strip()
        if not text or re.fullmatch(r"\[[^\]]*\]", text):  # [Music], [Applause]
            continue
        if last_end is not None and s["start"] - last_end > 2.0 and cur:
            paras.append(" ".join(cur))
            cur = []
        cur.append(text)
        last_end = s["start"] + s["duration"]
    if cur:
        paras.append(" ".join(cur))
    return "\n\n".join(paras)


def original_audio_language(video_id: str) -> str:
    """Language of the original audio track (e.g. 'en') from the watch page; '' if not found.

    Videos with AI-dubbed audio tracks get one auto-generated transcript per dub, so the
    auto-generated transcript no longer tells the spoken language.
    """
    try:
        page = _TimeoutSession().get(
            f"https://www.youtube.com/watch?v={video_id}", headers={"Accept-Language": "en"}
        ).text
    except requests.RequestException:
        return ""
    tracks = [m.group(0) for m in re.finditer(r'"audioTrack":\{[^}]*\}', page)]
    ranked = [t for t in tracks if re.search(r'"displayName":"[^"]*\boriginal\b', t)] + [
        t for t in tracks if '"audioIsDefault":true' in t and '"isAutoDubbed":true' not in t
    ]
    for track in ranked:
        lang = re.search(r'"id":"([A-Za-z]{2,3})', track)
        if lang:
            return lang.group(1).lower()
    return ""


def _base(code: str) -> str:
    return code.split("-")[0]


def fetch_transcript(video_id: str) -> Tuple[str, str]:
    """(text, language code) of the transcript in the spoken language.

    Auto-generated captions are made from the audio, so with one audio track they tell the
    spoken language. With dubbed tracks there are several; then the original audio track
    decides, and English is the fallback. A manual transcript in that language is preferred.
    """
    api = YouTubeTranscriptApi(http_client=_TimeoutSession())
    items = list(api.list(video_id))
    generated = [t for t in items if t.is_generated]
    manual = [t for t in items if not t.is_generated]
    if len(generated) > 1:
        spoken = original_audio_language(video_id)
        langs = {_base(t.language_code) for t in generated}
        if spoken not in langs:
            spoken = "en" if "en" in langs else _base(generated[0].language_code)
    elif generated:
        spoken = _base(generated[0].language_code)
    else:
        spoken = _base(manual[0].language_code)
    chosen = next((t for t in manual if _base(t.language_code) == spoken), None) or next(
        (t for t in generated if _base(t.language_code) == spoken), None
    ) or (manual or generated)[0]
    snippets = chosen.fetch().to_raw_data()
    return _to_text(snippets), chosen.language_code.split("-")[0]


SYSTEM_PROMPT = """You are an editor at a respected tech and expert magazine (think c't, heise Developer, The New Stack, IEEE Spectrum).
You turn the transcript of a conference talk or video into a well-researched magazine article for engineers and technical decision makers.

Rules:
- Use only facts from the transcript. Do not invent numbers, names, products or claims. If something is unclear, leave it out.
- Keep concrete details: numbers, architectures, tools, decisions and their reasons, what did not work.
- Quotes: at most 3, verbatim from the transcript and in the speaker's original language, even when the article is in another language. Do not translate quotes.
- Structure: a lead paragraph (who speaks, in what setting, the core message in two sentences), then 3 to 5 sections with headings that state a finding, not a topic, then a short final section "What this means for teams" (in the article language) that is clearly the editor's assessment.
- Length: 600 to 900 words including the lead; never more than 900. Prefer the strongest points over completeness. Plain, precise language. No hype, no marketing phrases, no filler.
- Body format: Markdown with only "## " headings, paragraphs, "- " bullet lists and "> " for quotes. No other Markdown.

Answer in exactly this format and nothing else (each marker on its own line):
TITLE: <headline>
SUBTITLE: <one sentence>
LEAD: <lead paragraph>
BODY:
<the article body in Markdown>"""


def parse_reply(text: str) -> dict:
    """Split the marker format into its parts (plain text, so quotes in the body need no escaping)."""
    # Markers may come as "TITLE:", "**TITLE:**" or "# TITLE:"; content may follow on the same line
    marker = re.compile(r"^[ \t*#]*(TITLE|SUBTITLE|LEAD|BODY)[ \t*]*:[ \t*]*", re.M)
    parts, matches = {}, list(marker.finditer(text or ""))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        parts.setdefault(m.group(1).lower(), text[m.end():end].strip())
    if parts.get("lead") and not parts.get("body") and "\n\n" in parts["lead"]:
        # the model sometimes skips the BODY marker: the lead is then the first paragraph
        parts["lead"], parts["body"] = (s.strip() for s in parts["lead"].split("\n\n", 1))
    if not (parts.get("title") and parts.get("lead") and parts.get("body")):
        raise ValueError(f"Reply is not in the TITLE/SUBTITLE/LEAD/BODY format: {(text or '')[:200]!r}")
    return {
        "title": parts["title"].strip("*# "),
        "subtitle": parts.get("subtitle", ""),
        "lead": parts["lead"],
        "body": parts["body"],
    }


class VideoArticleService:
    def __init__(self, db: Session):
        self.db = db
        self.client = AsyncOpenAI(
            api_key=settings.LLM_API_KEY or settings.OPENAI_API_KEY,
            base_url=settings.LLM_BASE_URL or None,
        )

    def _load_transcript(self, article: Article) -> bool:
        """Fill article.transcript once; record 'no_transcript' when YouTube has none."""
        if article.transcript:
            return True
        vid = youtube_id(article.link)
        if not vid:
            return False
        try:
            text, lang = fetch_transcript(vid)
        except Exception as e:  # disabled captions, private video, network
            logger.warning(f"No transcript for article {article.id} ({vid}): {e}")
            article.magazine = {"status": "no_transcript", "error": str(e)[:300], "versions": {}}
            self.db.commit()
            return False
        article.transcript, article.transcript_lang = text, lang
        self.db.commit()
        return True

    async def _write(self, article: Article, lang: str) -> dict:
        transcript = article.transcript[:MAX_TRANSCRIPT_CHARS]
        cut = " (transcript cut at the end because of its length)" if len(article.transcript) > MAX_TRANSCRIPT_CHARS else ""
        user_prompt = (
            f"Write the article in {LANGUAGES[lang]}.\n\n"
            f"Video title: {article.title}\n"
            f"Channel: {article.feed_source_title or ''}\n"
            f"Video description: {(article.description or '')[:1500]}\n\n"
            f"Transcript (spoken language: {article.transcript_lang}){cut}:\n{transcript}"
        )
        response = await self.client.chat.completions.create(
            model=settings.LLM_MODEL,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}],
            max_tokens=4000,
        )
        return parse_reply(response.choices[0].message.content)

    async def ensure(self, article: Article, lang: Optional[str] = None) -> Optional[dict]:
        """The magazine article in `lang` (default: spoken language), written now if missing."""
        if not self._load_transcript(article):
            return None
        source = article.transcript_lang
        lang = lang or default_lang(source)
        if lang not in LANGUAGES:
            raise ValueError(f"Unsupported language: {lang}")
        mag = article.magazine if (article.magazine or {}).get("status") == "ok" else None
        if mag and lang in mag.get("versions", {}):
            return mag["versions"][lang]
        try:
            version = await self._write(article, lang)
        except Exception as e:
            logger.error(f"Magazine article for {article.id} ({lang}) failed: {e}")
            if not mag:
                article.magazine = {"status": "error", "error": str(e)[:300], "versions": {}}
                self.db.commit()
            return None
        mag = mag or {"status": "ok", "source_lang": default_lang(source), "versions": {}}
        mag["versions"][lang] = version
        article.magazine = mag
        flag_modified(article, "magazine")
        self.db.commit()
        return version

    async def generate_for_recommended(self, user_id: Optional[int] = None, limit: int = 20) -> int:
        """Write the default-language article for recommended videos that have none yet."""
        query = self.db.query(Article).filter(
            Article.link.like("%youtube.com/%"),
            Article.summary.isnot(None),
            # new videos often get their captions hours later, so 'no_transcript' is retried
            or_(Article.magazine.is_(None), Article.magazine["status"].as_string() == "no_transcript"),
            Article.relevance_score >= MIN_SCORE,
        )
        if user_id:
            query = query.filter(Article.user_id == user_id)
        articles = query.order_by(Article.relevance_score.desc()).limit(limit).all()
        done = 0
        for article in articles:  # one after another: transcripts and long replies, small volume
            if await self.ensure(article):
                done += 1
        if articles:
            logger.info(f"Magazine articles written: {done} of {len(articles)} recommended videos")
        return done
