import { useEffect, useMemo, useState } from "react";
import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../apiClient";
import type {
  ContratAssociateStep,
  ContratAssociationPlan,
} from "../apiClient";
import { errorMessages } from "../errors";
import { ErrorList } from "../components/ErrorList";
import { CodeMerge } from "../components/CodeMerge";
import { ownerLabel, useCartoObjectIndex } from "./ContractOwnerSection";

// Étape 2 de « Associer… » (ticket 551113b9, epic 041b09e0) : la personne choisit le contrat
// gardé et la vue de chaque version reprise ; le serveur calcule le plan (`contrats/associate.py`,
// qui tient l'inventaire de tout ce qui désigne un contrat par sa clé) et l'écran l'affiche :
// versions, documents et schémas repris, liens repointés, contrats supprimés. Un remplacement
// d'un contenu différent demande la case « J'ai vu… » avant « Associer » (Gael, 17/12/2026 :
// « avertir si on écrase des fichiers qui sont differents »).

const ACTION_CLASS = {
  added: "badge-ok",
  same: "badge-ok",
  replaces: "badge-warn",
} as const;

const viewKey = (contract: string, version: string) =>
  `${contract}\u0000${version}`;

export function AssociateStep({
  spaceId,
  branchId,
  keys,
  initialKept,
  onBack,
  onDone,
}: {
  spaceId: string;
  branchId: string;
  keys: string[];
  /** La référence de la comparaison : gardée par défaut. */
  initialKept: string;
  onBack: () => void;
  /** Après l'association : la sélection se vide, la liste se relit. */
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const [kept, setKept] = useState(initialKept);
  // Vue choisie par version d'un absorbé ; absente : celle que la version porte déjà.
  const [views, setViews] = useState<Record<string, string>>({});
  const [prefilled, setPrefilled] = useState(false);
  const [seen, setSeen] = useState(false);
  const [diff, setDiff] = useState<ContratAssociateStep | null>(null);
  const body = useMemo(
    () => ({
      kept,
      keys,
      views: Object.entries(views).map(([k, view]) => {
        const [contract, version] = k.split("\u0000");
        return { contract, version, view };
      }),
    }),
    [kept, keys, views],
  );
  const plan = useQuery({
    queryKey: ["contratsAssociationPlan", spaceId, branchId, body],
    queryFn: () => api.planContratAssociation(spaceId, branchId, body),
    placeholderData: keepPreviousData,
  });
  const data = plan.data;
  // Le propriétaire de chaque contrat dans le choix du gardé (Gael, 19/12/2026) : deux
  // propriétaires peuvent désigner le même contrat, encore faut-il les voir.
  const owners = useCartoObjectIndex(spaceId, branchId).index;
  const ownerName = (ref: string) => ownerLabel(ref, owners.get(ref));
  // Préremplie quand le format n'a qu'une vue possible (ticket) : une version sans vue la reçoit ;
  // « aucune » reste au choix. Une seule fois, et de nouveau quand le gardé change.
  useEffect(() => {
    // Pas sur le plan d'avant (gardé changé, `keepPreviousData`) : ses versions ne sont plus les bonnes.
    if (!data || prefilled || plan.isPlaceholderData) return;
    setPrefilled(true);
    if (data.views.length !== 1) return;
    const only = data.views[0].key;
    const next: Record<string, string> = {};
    for (const s of data.steps)
      if (s.kind === "version" && s.view === "")
        next[viewKey(s.contract, s.item)] = only;
    if (Object.keys(next).length > 0) setViews(next);
  }, [data, prefilled, plan.isPlaceholderData]);
  const associate = useMutation({
    mutationFn: () =>
      api.associateContrats(spaceId, branchId, { ...body, confirmed: seen }),
    onSuccess: () => onDone(),
  });
  const replaced = data?.replaced ?? 0;
  const blocked =
    !data || plan.isFetching || (replaced > 0 && !seen) || associate.isPending;
  return (
    <div className="stack">
      <p className="muted small">{t("contratAssociateIntro")}</p>
      <label className="row">
        <span>{t("contratAssociateKept")}</span>
        <select
          className="input"
          aria-label={t("contratAssociateKept")}
          value={kept}
          onChange={(e) => {
            setKept(e.target.value);
            setViews({});
            setPrefilled(false);
            setSeen(false);
          }}
        >
          {keys.map((key) => {
            const head =
              data && [data.kept, ...data.absorbed].find((c) => c.key === key);
            return (
              <option key={key} value={key}>
                {head ? `${head.name} (${key})${head.owner ? ` — ${t("contratOwnerChip", { owner: ownerName(head.owner) })}` : ""}` : key}
              </option>
            );
          })}
        </select>
      </label>
      <ErrorList messages={plan.error ? errorMessages(t, plan.error) : []} />
      {plan.isPending ? <span className="spinner" aria-label="…" /> : null}
      {data ? (
        <>
          {data.owners_differ ? (
            <p className="carto-model-warn">{t("contratAssociateOwners")}</p>
          ) : null}
          <VersionsTable
            data={data}
            onView={(contract, version, view) => {
              setViews((v) => ({ ...v, [viewKey(contract, version)]: view }));
              setSeen(false);
            }}
            onDiff={setDiff}
          />
          <OtherItems data={data} onDiff={setDiff} />
          {diff ? (
            <Difference
              spaceId={spaceId}
              branchId={branchId}
              step={diff}
              onClose={() => setDiff(null)}
            />
          ) : null}
          <Links data={data} />
          <section
            className="stack stack-tight"
            aria-label={t("contratAssociateDeleted")}
          >
            <h3>{t("contratAssociateDeleted")}</h3>
            <ul className="contrats-compare-extra-list">
              {data.absorbed.map((c) => (
                <li key={c.key}>
                  {c.name} <span className="mono small">({c.key})</span>
                </li>
              ))}
            </ul>
          </section>
          {data.naming.map((n) => (
            <p
              key={`${n.source}:${n.path}`}
              role="alert"
              className="carto-model-warn"
            >
              {t("contratAssociateNaming", {
                source: n.source_label || n.source,
                path: n.path,
                key: n.key,
              })}
            </p>
          ))}
          {replaced > 0 ? (
            <label className="row">
              <input
                type="checkbox"
                checked={seen}
                onChange={(e) => setSeen(e.target.checked)}
              />
              <span>{t("contratAssociateSeen", { count: replaced })}</span>
            </label>
          ) : null}
        </>
      ) : null}
      <ErrorList
        messages={associate.error ? errorMessages(t, associate.error) : []}
      />
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={onBack}>
          {t("contratAssociateBack")}
        </button>
        <button
          type="button"
          className="btn btn-primary btn-sm"
          disabled={blocked}
          onClick={() => associate.mutate()}
        >
          {t("contratAssociateSubmit")}
        </button>
      </div>
    </div>
  );
}

function Result({
  step,
  onDiff,
}: {
  step: ContratAssociateStep;
  onDiff: (s: ContratAssociateStep) => void;
}) {
  const { t } = useTranslation();
  return (
    <span className="row">
      <span className={`badge ${ACTION_CLASS[step.action]}`}>
        {t(`contratAssociateAction.${step.action}`, { target: step.target })}
      </span>
      {step.action === "replaces" ? (
        <button
          type="button"
          className="btn-link small"
          onClick={() => onDiff(step)}
        >
          {t("contratAssociateShowDiff")}
        </button>
      ) : null}
    </span>
  );
}

function VersionsTable({
  data,
  onView,
  onDiff,
}: {
  data: ContratAssociationPlan;
  onView: (contract: string, version: string, view: string) => void;
  onDiff: (s: ContratAssociateStep) => void;
}) {
  const { t } = useTranslation();
  const steps = data.steps.filter((s) => s.kind === "version");
  const name = (key: string) =>
    data.absorbed.find((c) => c.key === key)?.name ?? key;
  return (
    <section
      className="stack stack-tight"
      aria-label={t("contratAssociateVersions")}
    >
      <h3>{t("contratAssociateVersions")}</h3>
      {steps.length === 0 ? (
        <p className="muted small">{t("contratAssociateNoVersion")}</p>
      ) : (
        <div className="contrats-compare-scroll">
          <table className="table contrats-compare-table">
            <thead>
              <tr>
                <th>{t("contratAssociateContract")}</th>
                <th>{t("contratAssociateVersion")}</th>
                <th>{t("contratAssociateView")}</th>
                <th>{t("contratAssociateResult")}</th>
              </tr>
            </thead>
            <tbody>
              {steps.map((s) => (
                <tr key={`${s.contract}:${s.item}`}>
                  <td>
                    {name(s.contract)}{" "}
                    <span className="mono small">({s.contract})</span>
                  </td>
                  <td className="mono">{s.item}</td>
                  <td>
                    <select
                      className="input"
                      aria-label={t("contratAssociateViewOf", {
                        contract: s.contract,
                        version: s.item,
                      })}
                      value={s.view}
                      onChange={(e) =>
                        onView(s.contract, s.item, e.target.value)
                      }
                    >
                      <option value="">{t("contratAssociateNoView")}</option>
                      {data.views.map((v) => (
                        <option key={v.key} value={v.key}>
                          {v.label}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <Result step={s} onDiff={onDiff} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function OtherItems({
  data,
  onDiff,
}: {
  data: ContratAssociationPlan;
  onDiff: (s: ContratAssociateStep) => void;
}) {
  const { t } = useTranslation();
  const steps = data.steps.filter((s) => s.kind !== "version");
  if (steps.length === 0) return null;
  return (
    <section
      className="stack stack-tight"
      aria-label={t("contratAssociateOthers")}
    >
      <h3>{t("contratAssociateOthers")}</h3>
      <ul className="contrats-compare-extra-list">
        {steps.map((s) => (
          <li key={`${s.kind}:${s.contract}:${s.item}`} className="row">
            <span>
              {t(`contratAssociateKind.${s.kind}`, {
                item: s.item,
                contract: s.contract,
              })}
            </span>
            <Result step={s} onDiff={onDiff} />
          </li>
        ))}
      </ul>
    </section>
  );
}

function Links({ data }: { data: ContratAssociationPlan }) {
  const { t } = useTranslation();
  const groups = [
    {
      kind: "objects",
      items: data.objects.map((o) =>
        t(
          o.cites_kept
            ? "contratAssociateObjectMerged"
            : "contratAssociateObject",
          {
            name: o.name,
            ref: o.ref,
            contracts: o.contracts.join(", "),
          },
        ),
      ),
    },
    {
      kind: "public",
      items: data.public_links.map((k) =>
        t("contratAssociatePublicLink", { key: k }),
      ),
    },
    { kind: "replaces", items: data.replaces },
  ];
  return (
    <section
      className="stack stack-tight"
      aria-label={t("contratAssociateLinks", { kept: data.kept.key })}
    >
      <h3>{t("contratAssociateLinks", { kept: data.kept.key })}</h3>
      {groups.map((g) => (
        <details key={g.kind}>
          <summary>
            {t(`contratAssociateLinkKind.${g.kind}`, { count: g.items.length })}
          </summary>
          <ul className="contrats-compare-extra-list">
            {g.items.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </details>
      ))}
    </section>
  );
}

function Difference({
  spaceId,
  branchId,
  step,
  onClose,
}: {
  spaceId: string;
  branchId: string;
  step: ContratAssociateStep;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const found = useQuery({
    queryKey: ["contratsAssociationDiff", spaceId, branchId, step],
    queryFn: () => api.contratAssociationDifference(spaceId, branchId, step),
  });
  const title = t("contratAssociateDiffTitle", {
    item: step.item,
    against: step.against,
    contract: step.contract,
  });
  return (
    <section className="stack stack-tight" aria-label={title}>
      <div className="row">
        <h3>{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          {t("contratCompareClose")}
        </button>
      </div>
      <ErrorList messages={found.error ? errorMessages(t, found.error) : []} />
      {found.data ? (
        <>
          <p className="muted small">
            {t("contratAssociateDiffSides", {
              against: step.against,
              contract: step.contract,
            })}
          </p>
          <CodeMerge
            path={found.data.path}
            left={found.data.current ?? ""}
            value={found.data.incoming ?? ""}
            readOnly
            label={title}
          />
        </>
      ) : null}
    </section>
  );
}
