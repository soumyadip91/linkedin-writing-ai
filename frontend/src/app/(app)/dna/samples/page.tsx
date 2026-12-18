"use client";

import { useRef, useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import { useMe } from "@/lib/auth";
import {
  AUTHORSHIP_LABELS,
  CONTENT_TYPE_LABELS,
  SAMPLE_PAGE,
  isSampleProcessing,
  segmentsWithQuotes,
  useCreateSample,
  useDeleteDocument,
  useDeleteSample,
  useDnaOptions,
  useDocuments,
  useReprocessSample,
  useSample,
  useSamples,
  useUpdateSample,
  useUploadSamples,
  wordCount,
  type SampleFilters,
  type SampleIn,
  type SampleSummary,
} from "@/lib/dna";

const CONTENT_TYPES = Object.keys(CONTENT_TYPE_LABELS);
const AUTHORSHIP = Object.keys(AUTHORSHIP_LABELS);

export default function DnaSamplesPage() {
  const me = useMe();
  const verified = me.data?.email_verified ?? false;
  const [mode, setMode] = useState<"paste" | "upload" | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  return (
    <div className="grid gap-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-2xl text-sm text-muted-foreground">
          Add posts, articles or newsletters you wrote. Quoted text,
          attributions and reposts are detected and ignored, so only your own
          words shape the profile.
        </p>
        <div className="flex gap-2">
          <Button
            variant={mode === "paste" ? "default" : "outline"}
            onClick={() => setMode(mode === "paste" ? null : "paste")}
            disabled={!verified}
            aria-expanded={mode === "paste"}
          >
            Paste text
          </Button>
          <Button
            variant={mode === "upload" ? "default" : "outline"}
            onClick={() => setMode(mode === "upload" ? null : "upload")}
            disabled={!verified}
            aria-expanded={mode === "upload"}
          >
            Upload files
          </Button>
        </div>
      </div>
      {!verified ? (
        <Alert tone="warning">Confirm your email address to add samples.</Alert>
      ) : null}
      {mode === "paste" ? <PasteForm onDone={() => undefined} /> : null}
      {mode === "upload" ? <UploadForm /> : null}
      <SampleList selected={selected} onSelect={setSelected} />
      {selected ? (
        <SampleDetailCard id={selected} onClose={() => setSelected(null)} />
      ) : null}
      <Documents />
    </div>
  );
}

function MetaFields({
  value,
  onChange,
  idPrefix,
}: {
  value: { content_type: string; authorship: string; topic: string };
  onChange: (
    patch: Partial<{ content_type: string; authorship: string; topic: string }>,
  ) => void;
  idPrefix: string;
}) {
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      <div className="grid gap-1">
        <Label htmlFor={`${idPrefix}-type`}>Content type</Label>
        <Select
          id={`${idPrefix}-type`}
          value={value.content_type}
          onChange={(e) => onChange({ content_type: e.target.value })}
        >
          {CONTENT_TYPES.map((t) => (
            <option key={t} value={t}>
              {CONTENT_TYPE_LABELS[t]}
            </option>
          ))}
        </Select>
      </div>
      <div className="grid gap-1">
        <Label htmlFor={`${idPrefix}-authorship`}>Who wrote it</Label>
        <Select
          id={`${idPrefix}-authorship`}
          value={value.authorship}
          onChange={(e) => onChange({ authorship: e.target.value })}
        >
          {AUTHORSHIP.map((a) => (
            <option key={a} value={a}>
              {AUTHORSHIP_LABELS[a]?.label ?? a}
            </option>
          ))}
        </Select>
      </div>
      <div className="grid gap-1">
        <Label htmlFor={`${idPrefix}-topic`}>Topic (optional)</Label>
        <Input
          id={`${idPrefix}-topic`}
          value={value.topic}
          maxLength={200}
          onChange={(e) => onChange({ topic: e.target.value })}
        />
      </div>
      <p className="text-xs text-muted-foreground sm:col-span-3">
        {AUTHORSHIP_LABELS[value.authorship]?.help}
      </p>
    </div>
  );
}

function PasteForm({ onDone }: { onDone: () => void }) {
  const create = useCreateSample();
  const options = useDnaOptions();
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [writtenAt, setWrittenAt] = useState("");
  const [meta, setMeta] = useState({
    content_type: "linkedin_post",
    authorship: "me",
    topic: "",
  });
  const [added, setAdded] = useState(0);
  const max = options.data?.max_sample_chars ?? 50000;

  function submit(event: FormEvent) {
    event.preventDefault();
    const payload: SampleIn = {
      title: title.trim() || null,
      body,
      content_type: meta.content_type as SampleIn["content_type"],
      authorship: meta.authorship as SampleIn["authorship"],
      topic: meta.topic.trim() || null,
      written_at: writtenAt || null,
    };
    create.mutate(payload, {
      onSuccess: () => {
        setTitle("");
        setBody("");
        setWrittenAt("");
        setAdded((n) => n + 1);
        onDone();
      },
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Paste a sample</CardTitle>
        <CardDescription>
          One piece of writing at a time. Keep the original line breaks.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="grid gap-3" onSubmit={submit}>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="grid gap-1">
              <Label htmlFor="sample-title">Title (optional)</Label>
              <Input
                id="sample-title"
                value={title}
                maxLength={300}
                onChange={(e) => setTitle(e.target.value)}
              />
            </div>
            <div className="grid gap-1">
              <Label htmlFor="sample-date">Written on (optional)</Label>
              <Input
                id="sample-date"
                type="date"
                value={writtenAt}
                onChange={(e) => setWrittenAt(e.target.value)}
              />
            </div>
          </div>
          <div className="grid gap-1">
            <Label htmlFor="sample-body">Text</Label>
            <Textarea
              id="sample-body"
              rows={10}
              value={body}
              maxLength={max}
              onChange={(e) => setBody(e.target.value)}
              required
            />
            <p className="text-xs text-muted-foreground">
              {wordCount(body)} words · {body.length.toLocaleString()} of{" "}
              {max.toLocaleString()} characters. At least 20 words.
            </p>
          </div>
          <MetaFields
            idPrefix="paste"
            value={meta}
            onChange={(patch) => setMeta((m) => ({ ...m, ...patch }))}
          />
          <div className="flex items-center gap-3">
            <Button type="submit" disabled={create.isPending || !body.trim()}>
              {create.isPending ? "Adding…" : "Add sample"}
            </Button>
            {added ? (
              <span
                className="text-sm text-muted-foreground"
                aria-live="polite"
              >
                Added {added} {added === 1 ? "sample" : "samples"}. Paste
                another or close this form.
              </span>
            ) : null}
          </div>
          {create.isError ? (
            <Alert tone="error">{errorMessage(create.error)}</Alert>
          ) : null}
        </form>
      </CardContent>
    </Card>
  );
}

function UploadForm() {
  const upload = useUploadSamples();
  const options = useDnaOptions();
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [meta, setMeta] = useState({
    content_type: "linkedin_post",
    authorship: "me",
    topic: "",
  });
  const maxMb = options.data
    ? Math.round(options.data.upload_max_bytes / 1_000_000)
    : null;

  function submit(event: FormEvent) {
    event.preventDefault();
    upload.mutate(
      {
        files,
        content_type: meta.content_type,
        authorship: meta.authorship,
        topic: meta.topic.trim() || undefined,
      },
      {
        onSuccess: () => {
          setFiles([]);
          if (input.current) input.current.value = "";
        },
      },
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Upload files</CardTitle>
        <CardDescription>
          Up to 10 files at once: PDF, Word, Markdown or plain text
          {maxMb ? `, ${maxMb} MB each` : ""}. Each file becomes one sample;
          files are scanned and their text extracted safely.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="grid gap-3" onSubmit={submit}>
          <div className="grid gap-1">
            <Label htmlFor="sample-files">Files</Label>
            <Input
              id="sample-files"
              ref={input}
              type="file"
              multiple
              accept=".pdf,.docx,.md,.markdown,.txt,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/markdown,text/plain"
              onChange={(e) =>
                setFiles(Array.from(e.target.files ?? []).slice(0, 10))
              }
            />
          </div>
          <MetaFields
            idPrefix="upload"
            value={meta}
            onChange={(patch) => setMeta((m) => ({ ...m, ...patch }))}
          />
          <div>
            <Button
              type="submit"
              disabled={upload.isPending || files.length === 0}
            >
              {upload.isPending
                ? "Uploading…"
                : `Upload ${files.length || ""} ${files.length === 1 ? "file" : "files"}`}
            </Button>
          </div>
          {upload.isError ? (
            <Alert tone="error">{errorMessage(upload.error)}</Alert>
          ) : null}
          {upload.data ? (
            <Alert tone={upload.data.rejected.length ? "warning" : "success"}>
              {upload.data.documents.length} uploaded and processing.
              {upload.data.rejected.length ? (
                <ul className="mt-1 list-disc pl-5">
                  {upload.data.rejected.map((r) => (
                    <li key={r.filename}>
                      {r.filename}: {r.message}
                    </li>
                  ))}
                </ul>
              ) : null}
            </Alert>
          ) : null}
        </form>
      </CardContent>
    </Card>
  );
}

function SampleStatus({ sample }: { sample: SampleSummary }) {
  if (isSampleProcessing(sample.status))
    return <Badge tone="info">Processing</Badge>;
  if (sample.status === "failed") return <Badge tone="error">Failed</Badge>;
  if (sample.authorship === "ai_assisted")
    return <Badge tone="warning">AI-assisted, not analysed</Badge>;
  if (!sample.included_in_analysis) return <Badge>Excluded</Badge>;
  return <Badge tone="success">Included</Badge>;
}

function SampleList({
  selected,
  onSelect,
}: {
  selected: string | null;
  onSelect: (id: string | null) => void;
}) {
  const [filters, setFilters] = useState<SampleFilters>({ offset: 0 });
  const [query, setQuery] = useState("");
  const samples = useSamples(filters);
  const update = useUpdateSample();
  const remove = useDeleteSample();
  const page = samples.data;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Samples{page ? ` (${page.total})` : ""}</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-3">
        <form
          className="flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setFilters((f) => ({
              ...f,
              q: query.trim() || undefined,
              offset: 0,
            }));
          }}
        >
          <Input
            aria-label="Search samples"
            placeholder="Search your samples"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="max-w-xs"
          />
          <Select
            aria-label="Content type"
            className="w-auto"
            value={filters.content_type ?? ""}
            onChange={(e) =>
              setFilters((f) => ({
                ...f,
                content_type: e.target.value || undefined,
                offset: 0,
              }))
            }
          >
            <option value="">All types</option>
            {CONTENT_TYPES.map((t) => (
              <option key={t} value={t}>
                {CONTENT_TYPE_LABELS[t]}
              </option>
            ))}
          </Select>
          <Button type="submit" variant="outline">
            Search
          </Button>
        </form>

        {samples.isPending ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : null}
        {samples.isError ? (
          <Alert tone="error">{errorMessage(samples.error)}</Alert>
        ) : null}
        {page && page.items.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {filters.q || filters.content_type
              ? "No samples match."
              : "No samples yet. Paste or upload your writing to start."}
          </p>
        ) : null}
        {page?.items.length ? (
          <ul className="divide-y divide-border">
            {page.items.map((s) => (
              <li
                key={s.id}
                className={`grid gap-2 py-3 ${selected === s.id ? "bg-muted/50" : ""}`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    className="text-left text-sm font-medium hover:underline"
                    onClick={() => onSelect(selected === s.id ? null : s.id)}
                    aria-expanded={selected === s.id}
                  >
                    {s.title}
                  </button>
                  <div className="flex flex-wrap gap-1">
                    <SampleStatus sample={s} />
                    {s.is_representative ? (
                      <Badge tone="info">Representative</Badge>
                    ) : null}
                  </div>
                </div>
                <p className="text-xs text-muted-foreground">
                  {CONTENT_TYPE_LABELS[s.content_type] ?? s.content_type} ·{" "}
                  {AUTHORSHIP_LABELS[s.authorship]?.label ?? s.authorship} ·{" "}
                  {s.own_word_count} of {s.word_count} words your own
                  {s.quoted_span_count
                    ? ` · ${s.quoted_span_count} quoted ${s.quoted_span_count === 1 ? "passage" : "passages"} ignored`
                    : ""}
                  {s.written_at ? ` · ${s.written_at}` : ""}
                  {s.source_resource_id ? " · from Resources" : ""}
                </p>
                {s.status === "failed" && s.error_message ? (
                  <p className="text-xs text-destructive">{s.error_message}</p>
                ) : null}
                <div className="flex flex-wrap gap-2">
                  {s.authorship !== "ai_assisted" && s.status === "ready" ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={update.isPending}
                      onClick={() =>
                        update.mutate({
                          id: s.id,
                          body: {
                            included_in_analysis: !s.included_in_analysis,
                          },
                        })
                      }
                    >
                      {s.included_in_analysis
                        ? "Exclude from analysis"
                        : "Include in analysis"}
                    </Button>
                  ) : null}
                  {s.status === "ready" && s.authorship !== "ai_assisted" ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={update.isPending}
                      onClick={() =>
                        update.mutate({
                          id: s.id,
                          body: { is_representative: !s.is_representative },
                        })
                      }
                    >
                      {s.is_representative
                        ? "Not representative"
                        : "Mark as representative"}
                    </Button>
                  ) : null}
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-destructive"
                    disabled={remove.isPending}
                    onClick={() => {
                      if (
                        window.confirm(
                          `Delete “${s.title}”? Observations it supports lose this evidence after the next analysis.`,
                        )
                      ) {
                        remove.mutate(s.id, {
                          onSuccess: () => selected === s.id && onSelect(null),
                        });
                      }
                    }}
                  >
                    Delete
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        ) : null}
        {update.isError ? (
          <Alert tone="error">{errorMessage(update.error)}</Alert>
        ) : null}
        {remove.isError ? (
          <Alert tone="error">{errorMessage(remove.error)}</Alert>
        ) : null}
        {page && page.total > SAMPLE_PAGE ? (
          <div className="flex items-center gap-2 text-sm">
            <Button
              size="sm"
              variant="outline"
              disabled={filters.offset === 0}
              onClick={() =>
                setFilters((f) => ({
                  ...f,
                  offset: Math.max(0, f.offset - SAMPLE_PAGE),
                }))
              }
            >
              Previous
            </Button>
            <span className="text-muted-foreground">
              {filters.offset + 1}–
              {Math.min(filters.offset + SAMPLE_PAGE, page.total)} of{" "}
              {page.total}
            </span>
            <Button
              size="sm"
              variant="outline"
              disabled={filters.offset + SAMPLE_PAGE >= page.total}
              onClick={() =>
                setFilters((f) => ({ ...f, offset: f.offset + SAMPLE_PAGE }))
              }
            >
              Next
            </Button>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

const QUOTE_KIND_LABELS: Record<string, string> = {
  blockquote: "block quote",
  quotation: "quotation",
  attribution: "attributed quote",
  repost: "reposted text",
};

function SampleDetailCard({
  id,
  onClose,
}: {
  id: string;
  onClose: () => void;
}) {
  const sample = useSample(id);
  const reprocess = useReprocessSample();
  if (sample.isPending)
    return <p className="text-sm text-muted-foreground">Loading sample…</p>;
  if (sample.isError)
    return <Alert tone="error">{errorMessage(sample.error)}</Alert>;
  const s = sample.data;
  const segments = segmentsWithQuotes(s.body, s.quote_spans);
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>{s.title}</CardTitle>
          <Button size="sm" variant="ghost" onClick={onClose}>
            Close
          </Button>
        </div>
        <CardDescription>
          Highlighted text is quoted from someone else and is not used to learn
          your style. {s.segment_count}{" "}
          {s.segment_count === 1 ? "passage" : "passages"} indexed
          {s.semantic_indexed ? " for semantic search" : ""}.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        <div className="max-h-[32rem] overflow-auto rounded-md border border-border p-3 text-sm whitespace-pre-wrap">
          {segments.map((seg, i) =>
            seg.quoted ? (
              <mark
                key={i}
                className="rounded bg-amber-100 px-0.5"
                title={`Ignored: ${QUOTE_KIND_LABELS[seg.kind ?? ""] ?? seg.kind}`}
              >
                {seg.text}
              </mark>
            ) : (
              <span key={i}>{seg.text}</span>
            ),
          )}
        </div>
        {s.status === "failed" || s.status === "ready" ? (
          <div>
            <Button
              size="sm"
              variant="outline"
              onClick={() => reprocess.mutate(s.id)}
              disabled={reprocess.isPending}
            >
              Process again
            </Button>
          </div>
        ) : null}
        {reprocess.isError ? (
          <Alert tone="error">{errorMessage(reprocess.error)}</Alert>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Documents() {
  const documents = useDocuments();
  const remove = useDeleteDocument();
  if (!documents.data?.length) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Uploaded files</CardTitle>
        <CardDescription>
          Deleting a file also deletes the samples made from it.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="divide-y divide-border">
          {documents.data.map((d) => (
            <li
              key={d.id}
              className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm"
            >
              <span>
                {d.filename}{" "}
                <span className="text-xs text-muted-foreground">
                  · {(d.size_bytes / 1024).toFixed(0)} KB · {d.status}
                </span>
                {d.error_message ? (
                  <span className="block text-xs text-destructive">
                    {d.error_message}
                  </span>
                ) : null}
              </span>
              <Button
                size="sm"
                variant="ghost"
                className="text-destructive"
                disabled={remove.isPending}
                onClick={() => {
                  if (window.confirm(`Delete ${d.filename} and its samples?`))
                    remove.mutate(d.id);
                }}
              >
                Delete
              </Button>
            </li>
          ))}
        </ul>
        {remove.isError ? (
          <Alert tone="error">{errorMessage(remove.error)}</Alert>
        ) : null}
      </CardContent>
    </Card>
  );
}
