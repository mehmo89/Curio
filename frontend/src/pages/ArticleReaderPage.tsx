import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ExternalLink, Loader2, PlayCircle } from "lucide-react";
import { getArticle, getMagazineArticle } from "../services/api";

type Lang = "en" | "de";
const LABELS: Record<Lang, string> = { en: "English", de: "Deutsch" };

/** Renders the small Markdown subset the article prompt allows: ## headings, paragraphs, - lists, > quotes. */
function ArticleBody({ body }: { body: string }) {
  const blocks = body.replace(/\r/g, "").split(/\n\s*\n/);
  return (
    <div className="space-y-5 text-lg leading-relaxed text-newspaper-900">
      {blocks.map((block, i) => {
        const text = block.trim();
        if (!text) return null;
        if (text.startsWith("## ")) {
          return (
            <h2 key={i} className="newspaper-heading text-2xl pt-4">
              {text.slice(3)}
            </h2>
          );
        }
        const lines = text.split("\n");
        if (lines.every((l) => l.trim().startsWith(">"))) {
          return (
            <blockquote
              key={i}
              className="border-l-4 border-newspaper-400 pl-5 italic font-serif text-xl text-newspaper-700"
            >
              {lines.map((l) => l.replace(/^\s*>\s?/, "")).join(" ")}
            </blockquote>
          );
        }
        if (lines.every((l) => /^\s*- /.test(l))) {
          return (
            <ul key={i} className="list-disc pl-6 space-y-2">
              {lines.map((l, j) => (
                <li key={j}>
                  <Inline text={l.replace(/^\s*- /, "")} />
                </li>
              ))}
            </ul>
          );
        }
        return (
          <p key={i}>
            <Inline text={lines.join(" ")} />
          </p>
        );
      })}
    </div>
  );
}

/** **bold** inside a paragraph; everything else stays plain text (no HTML is injected). */
function Inline({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return (
    <>
      {parts.map((p, i) =>
        p.startsWith("**") && p.endsWith("**") ? (
          <strong key={i}>{p.slice(2, -2)}</strong>
        ) : (
          <span key={i}>{p}</span>
        )
      )}
    </>
  );
}

export default function ArticleReaderPage() {
  const { id } = useParams();
  const articleId = Number(id);
  const [lang, setLang] = useState<Lang | undefined>(undefined); // undefined = spoken language

  const { data: article } = useQuery({
    queryKey: ["article", articleId],
    queryFn: () => getArticle(articleId),
    enabled: Number.isFinite(articleId),
  });

  const { data, isLoading, isFetching, error } = useQuery({
    queryKey: ["magazine", articleId, lang ?? "default"],
    queryFn: () => getMagazineArticle(articleId, lang),
    enabled: Number.isFinite(articleId),
    staleTime: Infinity,
    retry: false,
  });

  const current = (data?.lang ?? lang) as Lang | undefined;
  const image = data?.image_url || article?.image_urls?.[0] || article?.image_url;

  return (
    <article className="max-w-3xl mx-auto px-4 py-8">
      <div className="flex items-center justify-between mb-6">
        <Link
          to="/"
          className="inline-flex items-center gap-2 text-sm text-newspaper-600 hover:text-newspaper-900"
        >
          <ArrowLeft className="w-4 h-4" /> Back
        </Link>
        <div className="inline-flex border border-newspaper-300 rounded overflow-hidden text-sm">
          {(Object.keys(LABELS) as Lang[]).map((l) => (
            <button
              key={l}
              onClick={() => setLang(l)}
              disabled={isFetching}
              className={`px-3 py-1.5 ${
                current === l
                  ? "bg-newspaper-900 text-white"
                  : "bg-white text-newspaper-700 hover:bg-newspaper-100"
              }`}
              title={
                data?.available?.includes(l)
                  ? LABELS[l]
                  : `${LABELS[l]} (wird beim ersten Öffnen geschrieben)`
              }
            >
              {LABELS[l]}
              {data?.source_lang === l ? " · Original" : ""}
            </button>
          ))}
        </div>
      </div>

      {image && (
        <img src={image} alt="" className="w-full rounded mb-6 object-cover max-h-[420px]" />
      )}

      {(isLoading || isFetching) && (
        <div className="flex items-center gap-3 text-newspaper-600 py-12 justify-center">
          <Loader2 className="w-5 h-5 animate-spin" />
          <span>Artikel wird geladen oder geschrieben, das kann bis zu einer Minute dauern …</span>
        </div>
      )}

      {error && !isFetching && (
        <div className="py-8 text-newspaper-700">
          <p>
            {(error as any)?.response?.data?.detail ||
              "Der Artikel konnte nicht geladen werden."}
          </p>
          {article && (
            <a
              href={article.link}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-2 mt-4 underline"
            >
              Video öffnen <ExternalLink className="w-4 h-4" />
            </a>
          )}
        </div>
      )}

      {data && !isFetching && (
        <>
          <header className="mb-8">
            <h1 className="newspaper-heading text-4xl md:text-5xl leading-tight mb-4">
              {data.title}
            </h1>
            {data.subtitle && (
              <p className="font-serif italic text-xl text-newspaper-600 mb-4">{data.subtitle}</p>
            )}
            <div className="text-sm text-newspaper-600 flex flex-wrap gap-x-3">
              {data.channel && <span className="font-semibold">{data.channel}</span>}
              {data.published_date && (
                <span>{new Date(data.published_date).toLocaleDateString()}</span>
              )}
              <span>Artikel aus dem Video-Transkript, KI-geschrieben</span>
            </div>
          </header>
          <p className="text-xl leading-relaxed font-serif mb-8">{data.lead}</p>
          <ArticleBody body={data.body} />
          <footer className="mt-12 pt-6 border-t border-newspaper-300">
            <a
              href={data.video_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-2 font-semibold hover:underline"
            >
              <PlayCircle className="w-5 h-5" /> Video ansehen <ExternalLink className="w-4 h-4" />
            </a>
          </footer>
        </>
      )}
    </article>
  );
}
