import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import type {
  ContratCodeMethod,
  ContratCodeOperation,
  ContratCodeOrigin,
  ContratCodePlace,
} from "../apiClient";

// Contrat reconstruit depuis le code (ticket 9ec29768) : la collecte a gardé, pour chaque
// opération, la méthode, son fichier et sa ligne ; l'écran les rend utilisables — la classe
// s'ouvre dans l'explorateur raw, le fichier à la ligne dans la forge. Les adresses de forge
// viennent du serveur (`forge_url`) : l'écran n'en fabrique jamais. Sans forge connue, le
// fichier et la ligne restent en texte ; sans `sources:read` (ou sans source connue dans
// l'espace), pas de lien vers l'explorateur raw.

/** Un objet de l'explorateur raw (la classe, le module) : sa source, sélectionné. */
export function rawObjectHref(source: string, file: string): string {
  return `/sources?${new URLSearchParams({ tab: "raw", source, sel: file }).toString()}`;
}

function where(place: ContratCodePlace): string {
  return place.line ? `${place.file}:${place.line}` : place.file;
}

/** Le fichier (et la ligne) d'un point d'entrée : un lien vers la forge, sinon du texte. */
export function CodeFileLink({ place }: { place: ContratCodePlace }) {
  const { t } = useTranslation();
  if (!place.file) return null;
  return place.forge_url ? (
    <a
      className="mono small"
      href={place.forge_url}
      target="_blank"
      rel="noreferrer noopener"
      title={t("contratCode.openForgeAt", { where: where(place) })}
    >
      {where(place)}
    </a>
  ) : (
    <span className="mono small">{where(place)}</span>
  );
}

function ClassLink({
  source,
  classFile,
  canReadRaw,
}: {
  source: string;
  classFile: string;
  canReadRaw: boolean;
}) {
  const { t } = useTranslation();
  if (!classFile || !source || !canReadRaw) return null;
  return (
    <Link className="btn btn-sm" to={rawObjectHref(source, classFile)}>
      {t("contratCode.openClass")}
    </Link>
  );
}

function Access({ op }: { op: ContratCodeOperation }) {
  const { t } = useTranslation();
  return (
    <>
      {op.roles.length > 0 ? (
        <span className="small">
          {t("contratCode.roles")}{" "}
          <span className="mono">{op.roles.join(", ")}</span>
        </span>
      ) : null}
      {op.policies.length > 0 ? (
        <span className="small">
          {t("contratCode.policies")}{" "}
          <span className="mono">{op.policies.join(", ")}</span>
        </span>
      ) : null}
    </>
  );
}

/** Sous une opération de la lecture facile : sa méthode, son fichier à la ligne, sa classe. */
export function CodeOperationLinks({
  op,
  code,
  canReadRaw,
}: {
  op: ContratCodeOperation;
  code: ContratCodeOrigin;
  canReadRaw: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div
      className="row contrats-code-op"
      role="group"
      aria-label={t("contratCode.operationLabel")}
    >
      {op.function ? (
        <span className="small">
          {t("contratCode.method")}{" "}
          <strong className="mono">{op.function}</strong>
        </span>
      ) : null}
      <CodeFileLink place={op} />
      <ClassLink
        source={code.source}
        classFile={code.class_file}
        canReadRaw={canReadRaw}
      />
      <Access op={op} />
    </div>
  );
}

/** En tête d'une colonne de la comparaison : la méthode d'un contrat reconstruit. */
export function CodeMethodLinks({
  method,
  canReadRaw,
}: {
  method: ContratCodeMethod;
  canReadRaw: boolean;
}) {
  const { t } = useTranslation();
  return (
    <span className="stack stack-tight contrats-code-method">
      {method.function ? (
        <span className="small">
          {t("contratCode.method")}{" "}
          <strong className="mono">{method.function}</strong>
        </span>
      ) : null}
      <CodeFileLink place={method} />
      <ClassLink
        source={method.source}
        classFile={method.class_file}
        canReadRaw={canReadRaw}
      />
    </span>
  );
}

/** En tête d'une version reconstruite : source, classe ou fichier, module, et les points
 * d'entrée que la collecte n'a pas pu placer ou a écartés. */
export function CodeOriginHeader({
  code,
  canReadRaw,
}: {
  code: ContratCodeOrigin;
  canReadRaw: boolean;
}) {
  const { t } = useTranslation();
  const raw = canReadRaw && Boolean(code.source);
  return (
    <div
      className="stack stack-tight contrats-code-origin"
      role="group"
      aria-label={t("contratCode.title")}
    >
      <p className="small">
        <strong>{t("contratCode.title")}</strong>
        {code.source ? (
          <>
            {" · "}
            {t("contratCode.source")}{" "}
            <span className="mono">{code.source}</span>
          </>
        ) : null}
        {code.class_file ? (
          <>
            {" · "}
            {t("contratCode.class")}{" "}
            {raw ? (
              <Link
                className="mono"
                to={rawObjectHref(code.source, code.class_file)}
                title={t("contratCode.openClass")}
              >
                {code.class_file}
              </Link>
            ) : (
              <span className="mono">{code.class_file}</span>
            )}
          </>
        ) : null}
        {code.file ? (
          <>
            {" · "}
            {t("contratCode.file")} <span className="mono">{code.file}</span>
          </>
        ) : null}
        {code.module_file ? (
          <>
            {" · "}
            {t("contratCode.module")}{" "}
            {raw ? (
              <Link
                className="mono"
                to={rawObjectHref(code.source, code.module_file)}
              >
                {code.module_file}
              </Link>
            ) : (
              <span className="mono">{code.module_file}</span>
            )}
          </>
        ) : null}
      </p>
      {code.main_forge_url ? (
        <div className="row">
          <a
            className="btn btn-sm"
            href={code.main_forge_url}
            target="_blank"
            rel="noreferrer noopener"
            title={code.main_file}
          >
            {t("contratCode.openForge")}
          </a>
        </div>
      ) : code.main_file && !code.file ? (
        <p className="small">
          {t("contratCode.file")} <span className="mono">{code.main_file}</span>
        </p>
      ) : null}
      {code.unplaced.length > 0 ? (
        <details>
          <summary className="small">
            {t("contratCode.unplaced", { count: code.unplaced.length })}
          </summary>
          <ul className="list-plain small">
            {code.unplaced.map((u, i) => (
              <li
                key={`${u.function}:${u.file}:${u.line ?? ""}:${i}`}
                className="row"
              >
                <span className="mono">{u.verb}</span>{" "}
                <strong className="mono">{u.function}</strong>{" "}
                <CodeFileLink place={u} />
                <span className="muted">
                  {t(`contratCode.reason.${u.reason}`, {
                    defaultValue: u.reason,
                  })}
                </span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {code.collisions.length > 0 ? (
        <details>
          <summary className="small">
            {t("contratCode.collisions", { count: code.collisions.length })}
          </summary>
          <ul className="list-plain small">
            {code.collisions.map((c) => (
              <li key={`${c.verb} ${c.path}`} className="stack stack-tight">
                <span className="mono">
                  {c.verb} {c.path}
                </span>
                <span className="row">
                  {t("contratCode.kept")}{" "}
                  <strong className="mono">{c.kept.function}</strong>{" "}
                  <CodeFileLink place={c.kept} />
                </span>
                {c.dropped.map((d, i) => (
                  <span key={`${d.function}:${i}`} className="row">
                    {t("contratCode.dropped")}{" "}
                    <strong className="mono">{d.function}</strong>{" "}
                    <CodeFileLink place={d} />
                  </span>
                ))}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}
