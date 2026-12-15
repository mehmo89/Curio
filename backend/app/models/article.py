from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    Boolean,
    ForeignKey,
    Float,
    JSON,
)
from sqlalchemy.orm import relationship
from datetime import datetime
from app.core.database import Base


class Article(Base):
    __tablename__ = "articles"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    feed_id = Column(
        Integer, ForeignKey("feeds.id"), nullable=True
    )  # Nullable: articles remain when feed is deleted
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=True)

    # Original article data from RSS
    title = Column(String, nullable=False)
    link = Column(String, unique=True, nullable=False, index=True)
    description = Column(Text)
    content = Column(Text)
    author = Column(String)
    published_date = Column(DateTime)

    # LLM enhanced data
    llm_title = Column(String)  # LLM-generated improved title
    llm_subtitle = Column(String)  # LLM-generated subtitle/tagline
    llm_summary = Column(Text)  # LLM-generated summary
    llm_category_suggestion = Column(String)  # LLM-suggested category name
    image_urls = Column(JSON)  # List of image URLs extracted by LLM

    # LLM analysis
    summary = Column(Text)  # Kept for backward compatibility
    relevance_score = Column(Float, default=0.0)  # >= 0.6 means "recommended"

    # User feedback and score adjustment
    user_vote = Column(Integer, default=0)  # 0 = neutral, -1 = downvote
    vote_updated_at = Column(DateTime, nullable=True)
    adjusted_relevance_score = Column(
        Float, nullable=True
    )  # Final score after downvote adjustment
    score_adjustment_reason = Column(Text, nullable=True)  # Brief explanation for UI

    # Duplicate detection
    is_duplicate = Column(Boolean, default=False)  # True if article is a duplicate
    duplicate_of_id = Column(
        Integer, ForeignKey("articles.id", ondelete="SET NULL"), nullable=True
    )  # Points to the best/original article
    # Store embeddings as JSON text - compatible with all PostgreSQL installations
    # Note: Despite the name, this field stores embeddings generated from title+summary
    # for better duplicate detection accuracy
    title_embedding = Column(
        Text, nullable=True
    )  # OpenAI embedding for similarity (JSON array)

    # Newspaper tracking
    # Format: {"2025-01-15": "today", "2025-01-16": "technology"}
    # Tracks which newspaper edition (date) and which section the article appeared in
    newspaper_appearances = Column(JSON, default=dict)

    # Video articles (YouTube): transcript and magazine-style article per language
    transcript = Column(Text, nullable=True)
    transcript_lang = Column(String, nullable=True)  # e.g. "en"
    # {"source_lang": "en", "status": "ok" | "no_transcript" | "error",
    #  "versions": {"en": {"title", "subtitle", "lead", "body"}, "de": {...}}}
    magazine = Column(JSON, nullable=True)

    # Metadata
    is_read = Column(Boolean, default=False)  # False = "NEW" article, True = read
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    user = relationship("User", back_populates="articles")
    feed = relationship("Feed", back_populates="articles")
    category = relationship("Category", back_populates="articles")
    duplicate_of = relationship(
        "Article", remote_side=[id], foreign_keys=[duplicate_of_id]
    )

    @property
    def feed_source_title(self):
        """Dynamic property to get feed source title from relationship."""
        if self.feed:
            return self.feed.source_title
        elif self.feed_id is None:
            return "Nonexistent feed"  # Feed was deleted
        return None

    @property
    def magazine_langs(self):
        """Languages in which a magazine article exists (empty when none)."""
        if self.magazine and self.magazine.get("status") == "ok":
            return sorted((self.magazine.get("versions") or {}).keys())
        return []

    @property
    def magazine_source_lang(self):
        """Default language of the magazine article: the video's spoken language."""
        return (self.magazine or {}).get("source_lang")
