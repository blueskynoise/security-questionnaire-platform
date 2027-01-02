import * as RD from "@radix-ui/react-dialog";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Command } from "cmdk";
import { Archive, ArrowRight, Bot, ClipboardList, FilePlus2, FileStack, HelpCircle, History, ListChecks, LogOut, Monitor, Moon, Plus, Search, Sun, Upload, Users } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { api, type SessionInfo } from "../../lib/api";
import { formatMonth, formatNumber, plural } from "../../lib/format";
import { marked } from "../../lib/highlight";
import { knowledgeCan } from "../../lib/knowledge";
import type { Questionnaire } from "../../lib/questionnaires";
import { lastPlaces } from "../../lib/recent";
import { CATEGORY_LABELS } from "../../lib/review";
import { decisionLabel, searchApi, standing, type Found } from "../../lib/search";
import { can } from "../../lib/session";
import { setTheme } from "../../lib/theme";
import { CATEGORY_TONE } from "../../pages/review/Topic";
import { QUESTIONNAIRES_KEY } from "../../pages/questionnaires/List";
import { Badge, type Tone } from "../ui/Badge";
import { Spinner } from "../ui/Feedback";
import { visibleNav } from "./nav";

const MODES = [
  ["light", "Use light mode", Sun],
  ["dark", "Use dark mode", Moon],
  ["system", "Match the system's mode", Monitor],
] as const;

export function useCommandPaletteHotkey(open: () => void) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        open();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
}

interface Entry {
  label: string;
  /** Other words people would type for it. */
  words?: string;
  icon: typeof Search;
  run: () => void;
  /** Set when it leads to a page that is listed anyway, so a search offers it once. */
  samePage?: boolean;
}

const GROUP = "pb-1 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:pt-2.5 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:text-fg-muted";
const ITEM = "flex cursor-pointer gap-3 rounded-md px-2.5 py-2 text-sm text-fg data-[selected=true]:bg-accent-subtle";

/** Starts where the person types: the words of a result, then what they need to know before using it. */
function Hit({ value, icon: Icon, title, above, meta, badge, onSelect }: { value: string; icon: typeof Search; title: ReactNode; above?: ReactNode; meta?: ReactNode; badge?: { label: string; tone: Tone } | null; onSelect: () => void }) {
  return (
    <Command.Item value={value} onSelect={onSelect} className={ITEM}>
      <Icon size={15} aria-hidden="true" className="mt-0.5 shrink-0 text-fg-muted" />
      <span className="min-w-0 flex-1">
        {above && <span className="block truncate text-xs text-fg-muted">{above}</span>}
        <span className="line-clamp-2">{title}</span>
        {(badge || meta) && (
          <span className="mt-1 flex items-center gap-2 text-xs text-fg-muted">
            {badge && <Badge tone={badge.tone}>{badge.label}</Badge>}
            <span className="truncate">{meta}</span>
          </span>
        )}
      </span>
    </Command.Item>
  );
}

function More({ value, label, onSelect }: { value: string; label: string; onSelect: () => void }) {
  return (
    <Command.Item value={value} onSelect={onSelect} className={`${ITEM} items-center text-fg-muted`}>
      <ArrowRight size={15} aria-hidden="true" className="shrink-0" /> {label}
    </Command.Item>
  );
}

function Results({ f, q, go }: { f: Found; q: string; go: (to: string) => void }) {
  const enc = encodeURIComponent(q);
  const { statements: st, decisions: de, past, questions: qs, questionnaires: qn } = f;
  return (
    <>
      {!!st?.items.length && (
        <Command.Group heading={st.closest ? "Answer library, closest" : "Answer library"} className={GROUP}>
          {st.items.map((s) => (
            <Hit key={s.id} value={`s-${s.id}`} icon={FileStack} title={marked(s.statement, q)} badge={standing(s)} meta={[s.display_id, s.topic].filter(Boolean).join(" · ")} onSelect={() => go(`/library?q=${enc}&item=${s.id}`)} />
          ))}
          {st.total > st.items.length && <More value="s-more" label={`All ${formatNumber(st.total)} in the answer library`} onSelect={() => go(`/library?q=${enc}`)} />}
        </Command.Group>
      )}
      {!!de?.items.length && (
        <Command.Group heading="Decisions to make" className={GROUP}>
          {de.items.slice(0, 3).map((t) => (
            <Hit
              key={t.id}
              value={`d-${t.id}`}
              icon={ListChecks}
              title={marked(t.question ?? t.statements.find((x) => x.text)?.text ?? "Restricted", q)}
              badge={{ label: CATEGORY_LABELS[t.category], tone: CATEGORY_TONE[t.category] }}
              meta={plural(t.questionnaires, "questionnaire")}
              onSelect={() => go(`/review?q=${enc}&topic=${t.id}`)}
            />
          ))}
          {de.total > 3 && <More value="d-more" label={`All ${formatNumber(de.total)} decisions`} onSelect={() => go(`/review?q=${enc}`)} />}
        </Command.Group>
      )}
      {!!past?.items.length && (
        <Command.Group heading={past.closest ? "Past answers, closest" : "Past answers"} className={GROUP}>
          {past.items.map((h) => (
            <Hit
              key={h.answer_version_id}
              value={`p-${h.answer_version_id}`}
              icon={Archive}
              above={marked(h.question, q)}
              title={marked([h.choice && `${h.choice}.`, h.answer].filter(Boolean).join(" "), q)}
              badge={h.restricted ? { label: "Restricted", tone: "warning" } : decisionLabel(h.decision)}
              meta={[plural(h.questionnaires, "questionnaire"), h.date && `last in ${formatMonth(h.date)}`].filter(Boolean).join(", ")}
              onSelect={() => go(`/past-answers?q=${enc}&said=${h.answer_version_id}`)}
            />
          ))}
          {past.total > past.items.length && !past.closest && <More value="p-more" label={`All ${formatNumber(past.answers)} past answers`} onSelect={() => go(`/past-answers?q=${enc}`)} />}
        </Command.Group>
      )}
      {!!qs?.items.length && (
        <Command.Group heading="Questions being answered" className={GROUP}>
          {qs.items.map((x) => (
            <Hit key={x.id} value={`q-${x.id}`} icon={HelpCircle} title={marked(x.text, q)} meta={`${x.questionnaire}${x.completed ? ", completed" : ""}`} onSelect={() => go(`/questionnaires/${x.questionnaire_id}?q=${x.id}`)} />
          ))}
        </Command.Group>
      )}
      {!!qn?.items.length && (
        <Command.Group heading="Questionnaires" className={GROUP}>
          {qn.items.map((x) => (
            <Hit
              key={x.id}
              value={`n-${x.id}`}
              icon={ClipboardList}
              title={marked(x.title, q)}
              badge={x.origin === "historical" ? { label: "Past", tone: "neutral" } : null}
              meta={[x.customer, x.date && formatMonth(x.date)].filter(Boolean).join(" · ")}
              onSelect={() => go(x.origin === "historical" ? `/past-answers?from=${x.display_id}` : `/questionnaires/${x.id}`)}
            />
          ))}
        </Command.Group>
      )}
    </>
  );
}

/** One place to find anything and to go anywhere. Everything typed is looked for in all of it. */
function Body({ session, go, run, onLogout }: { session: SessionInfo; go: (to: string) => void; run: (fn: () => void) => void; onLogout: () => void }) {
  const [text, setText] = useState("");
  const [asked, setAsked] = useState("");
  useEffect(() => {
    const wait = setTimeout(() => setAsked(text.trim()), 140);
    return () => clearTimeout(wait);
  }, [text]);
  const q = text.trim();
  const found = useQuery({
    queryKey: ["search", asked],
    queryFn: ({ signal }) => searchApi.everything(asked, signal),
    enabled: asked.length > 1,
    placeholderData: keepPreviousData,
    staleTime: 15_000,
  });
  const places = useMemo(() => lastPlaces(session.person?.id ?? "").slice(0, 3), [session.person?.id]);
  const list = useQuery({ queryKey: QUESTIONNAIRES_KEY, queryFn: () => api<Questionnaire[]>("/api/questionnaires"), enabled: places.length > 0 && can.readQuestionnaires(session), staleTime: 30_000 });
  const recent = places.flatMap((p) => {
    const x = list.data?.find((l) => l.id === p.id && l.status === "open");
    return x ? [{ ...x, at: p.question }] : [];
  });

  const edit = knowledgeCan.edit(session.person?.roles ?? []);
  const actions = ([
    can.manageQuestionnaires(session) && { label: "New questionnaire", words: "import upload start customer", icon: Plus, run: () => go("/questionnaires?import=1") },
    can.importHistory(session) && { label: "Import past answers", words: "upload history bulk", icon: Upload, run: () => go("/imports") },
    can.readHistory(session) && { label: "Review decisions", words: "queue suggested statements approve", icon: ListChecks, run: () => go("/review"), samePage: true },
    edit && { label: "Write a statement", words: "new add knowledge library", icon: FilePlus2, run: () => go("/library?new=1") },
  ] as (Entry | false)[]).filter((x) => !!x);
  const more = ([
    can.readHistory(session) && { label: "Analysis history", words: "runs coverage build", icon: History, run: () => go("/past-answers/analysis") },
    can.manageAi(session) && { label: "AI settings", words: "provider model key drafting", icon: Bot, run: () => go("/settings/ai") },
    can.managePeople(session) && { label: "People", words: "invite team roles access", icon: Users, run: () => go("/settings/people") },
    ...(session.branding.allow_mode_switch ? MODES.map(([mode, label, icon]) => ({ label, words: "appearance theme", icon, run: () => run(() => setTheme(mode)) })) : []),
    { label: "Sign out", words: "log out", icon: LogOut, run: () => run(onLogout) },
  ] as (Entry | false)[]).filter((x) => !!x);
  const pages: Entry[] = visibleNav(session, { built: true }).map((i) => ({ label: i.label, icon: i.icon, run: () => go(i.to) }));
  const fits = (e: Entry) => q.toLowerCase().split(/\s+/).every((w) => `${e.label} ${e.words ?? ""}`.toLowerCase().split(/\s+/).some((x) => x.startsWith(w)));
  const commands = q ? [...pages, ...actions.filter((a) => !a.samePage), ...more].filter(fits) : [];

  const fresh = asked === q && !found.isPlaceholderData;
  const f = q.length > 1 ? found.data : undefined;
  const nothing = !!f && fresh && !commands.length && ![f.statements, f.past, f.decisions, f.questions, f.questionnaires].some((s) => s?.items.length);
  const entry = (e: Entry) => (
    <Command.Item key={e.label} value={`go-${e.label}`} onSelect={e.run} className={`${ITEM} items-center`}>
      <e.icon size={15} aria-hidden="true" className="shrink-0 text-fg-muted" /> {e.label}
    </Command.Item>
  );
  return (
    <Command label="Search" shouldFilter={false} loop className="flex min-h-0 flex-col">
      <div className="flex items-center gap-3 border-b border-border px-4">
        <Search size={16} aria-hidden="true" className="shrink-0 text-fg-muted" />
        <Command.Input autoFocus value={text} onValueChange={setText} placeholder="Search answers, questions and questionnaires" className="h-13 min-w-0 flex-1 bg-transparent text-base text-fg outline-none placeholder:text-fg-muted" />
        {(found.isFetching || (q.length > 1 && asked !== q)) && <Spinner size={14} label="" />}
      </div>
      <Command.List className="max-h-[min(34rem,65dvh)] overflow-auto px-1.5 pb-1.5">
        {!q && recent.length > 0 && (
          <Command.Group heading="Continue" className={GROUP}>
            {recent.map((x) => (
              <Hit key={x.id} value={`r-${x.id}`} icon={ClipboardList} title={x.title} meta={`${formatNumber(x.progress.total - x.progress.resolved)} of ${formatNumber(x.progress.total)} left`} onSelect={() => go(`/questionnaires/${x.id}${x.at ? `?q=${x.at}` : ""}`)} />
            ))}
          </Command.Group>
        )}
        {!q && (
          <>
            <Command.Group heading="Do" className={GROUP}>
              {actions.map(entry)}
            </Command.Group>
            <Command.Group heading="Go to" className={GROUP}>
              {pages.map(entry)}
            </Command.Group>
            <Command.Group heading="More" className={GROUP}>
              {more.map(entry)}
            </Command.Group>
          </>
        )}
        {commands.length > 0 && (
          <Command.Group heading="Commands" className={GROUP}>
            {commands.slice(0, 5).map(entry)}
          </Command.Group>
        )}
        {f && <Results f={f} q={asked} go={go} />}
        {found.error && q.length > 1 && <p className="px-3 py-4 text-sm text-danger">Search isn't working right now. {found.error.message}</p>}
        {nothing && (
          <p role="status" className="px-3 py-6 text-center text-sm text-fg-muted">
            Nothing mentions “{q}”. Try fewer or other words.
          </p>
        )}
      </Command.List>
    </Command>
  );
}

export function CommandPalette({ open, onOpenChange, session, onLogout }: { open: boolean; onOpenChange: (o: boolean) => void; session: SessionInfo; onLogout: () => void }) {
  const navigate = useNavigate();
  const run = (fn: () => void) => {
    onOpenChange(false);
    fn();
  };
  return (
    <RD.Root open={open} onOpenChange={onOpenChange}>
      <RD.Portal>
        <RD.Overlay className="animate-fade fixed inset-0 z-40 bg-black/50" />
        <RD.Content className="animate-pop fixed top-[max(1rem,10vh)] left-1/2 z-50 w-[calc(100vw-2rem)] max-w-2xl -translate-x-1/2 overflow-hidden rounded-xl border border-border bg-surface-raised shadow-raised">
          <RD.Title className="sr-only">Search</RD.Title>
          <RD.Description className="sr-only">Type to find answers, questions and questionnaires, or to go somewhere</RD.Description>
          <Body session={session} go={(to) => run(() => navigate(to))} run={run} onLogout={onLogout} />
        </RD.Content>
      </RD.Portal>
    </RD.Root>
  );
}
