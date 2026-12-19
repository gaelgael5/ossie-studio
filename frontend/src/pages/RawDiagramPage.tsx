import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { RawDiagramDetail, RawDiagramItem } from '../apiClient'
import { errorMessages } from '../errors'
import { ClassDiagram } from '../components/ClassDiagram'
import { ErrorList } from '../components/ErrorList'
import { CodeViewer } from '../components/CodeViewer'
import { CopyButton } from '../components/CopyButton'
import { PlantUmlClassDiagram } from '../components/PlantUmlClassDiagram'
import { PlantUmlSequenceDiagram } from '../components/PlantUmlSequenceDiagram'
import { MermaidDiagram } from '../components/MermaidDiagram'
import { PlantUmlDiagram } from '../components/PlantUmlDiagram'
import type { PlantUmlInclude } from '../plantuml/types'
import { ExposeSequenceInCarto } from '../cartographie/ExposeSequence'
import { proposedSequenceName } from '../cartographie/RawSequencePicker'

// Vue d'un diagramme collecté dans l'explorateur raw (ticket docflow ee2949c2) : le
// rendu, et le texte source dans un onglet. Mermaid se rend dans le navigateur (la
// bibliothèque déjà utilisée par l'éditeur Markdown). PlantUML d'un autre genre que les
// classes et la séquence : le moteur officiel @plantuml/core, dans le navigateur (ticket
// docflow 035c5fe0, décision de Gael du 14/12/2026 sur l'étude 9b17aa42), avec les
// fichiers inclus collectés (ticket eb301079). Aucun appel vers un serveur de rendu, jamais.
//
// Un diagramme Mermaid de classes ou entité-relation (genres `class` et `er`, ticket
// docflow 9cd9eff0) est dessiné par le composant `<urban-class>`, en lecture seule. Un
// diagramme mal formé garde le chemin d'avant : sa cause en tête, et ce que Mermaid en dit.
// Un diagramme de classes PlantUML (genre `class`, ticket docflow bdc64705) est converti
// par le composant puis dessiné de même (`PlantUmlClassDiagram`). Seul le genre `class` :
// le composant ne convertit pas les entités PlantUML (`entity … {`, `@startchen`, genre
// `er`), qui gardent « rendu à venir ». Une séquence PlantUML (genre `sequence`, Gael
// 13/12/2026) est convertie en Mermaid par urban-sequence puis dessinée par Mermaid
// (`PlantUmlSequenceDiagram`). Un bloc signalé à la collecte (`@startuml` sans `@enduml`)
// garde aussi le chemin d'avant.

const STALE_MS = 30_000
// Une seule liste vide : une nouvelle à chaque rendu relancerait le dessin PlantUML.
const NO_INCLUDES: PlantUmlInclude[] = []
const NO_PATHS: string[] = []

/** Les genres que dessine `<urban-class>`. */
const CLASS_KINDS: ReadonlySet<string> = new Set(['class', 'er'])

/** Le texte Mermaid sans son bloc `---` de configuration (titre, thème) : le composant
 * lit un `classDiagram` ou un `erDiagram` nu. Les lignes du bloc restent, vides — les
 * numéros de ligne ne bougent pas. Même règle que le serveur (`parsers/mermaid.py`) : le
 * bloc est la première ligne non vide `---`, jusqu'à la ligne `---` suivante. */
export function withoutFrontMatter(text: string): string {
  const lines = text.split('\n')
  const first = lines.findIndex((line) => line.trim() !== '')
  if (first === -1 || lines[first].trim() !== '---') return text
  const end = lines.findIndex((line, index) => index > first && line.trim() === '---')
  if (end === -1) return text
  return lines.map((line, index) => (index <= end ? '' : line)).join('\n')
}

/** Chemin d'une copie de diagramme sous `raw/diagrams/` : `<fichier>/<n>.<puml|mmd>`. */
const COPY_PATH = /.\/[1-9][0-9]*\.(puml|mmd)$/

export function isDiagramSelection(sel: string): boolean {
  return COPY_PATH.test(sel)
}

/** Le pictogramme d'un format de diagramme. */
export const DIAGRAM_GLYPHS: Record<RawDiagramItem['format'], string> = { plantuml: 'PUML', mermaid: 'MMD' }

/** Le nom du fichier d'origine, et le rang du diagramme quand le fichier en a plusieurs
 * (on ne le sait que si le rang dépasse 1 : `flux.puml #2`). Un bloc d'un Markdown porte
 * toujours son rang : le document n'est pas lui-même un diagramme (`archi.md #1`, ticket
 * 945275bd). */
export function diagramName(d: Pick<RawDiagramItem, 'origin' | 'block'>): string {
  const name = d.origin.split('/').pop() ?? d.origin
  return d.block > 1 || /\.(md|markdown)$/i.test(name) ? `${name} #${d.block}` : name
}

/** Le texte source du diagramme, avec « Copier » au-dessus (Gael, 19/12/2026). */
function SourceText({ text, label }: { text: string; label: string }) {
  const { t } = useTranslation()
  return (
    <div className="stack-tight">
      <div className="row raw-diagram-source-actions">
        <CopyButton text={text} button label={t('rawDiagram.copySource')} />
      </div>
      <CodeViewer value={text} label={label} maxHeight={760} language="plaintext" />
    </div>
  )
}

function DiagramFacts({ data }: { data: RawDiagramDetail }) {
  const { t } = useTranslation()
  const sequence = data.kind === 'sequence'
  return (
    <dl className="raw-diagram-facts">
      <dt>{t('rawDiagram.kindLabel')}</dt>
      <dd>{t(`rawDiagram.kind.${data.kind}`, { defaultValue: data.kind })}</dd>
      <dt>{t('rawDiagram.origin')}</dt>
      <dd className="mono">
        {data.origin}
        {data.block > 1 ? ` · ${t('rawDiagram.block', { block: data.block })}` : null}
      </dd>
      {sequence ? (
        <>
          <dt>{t('rawDiagram.participants', { count: data.participants.length })}</dt>
          <dd>
            {data.participants.length === 0 ? (
              <span className="muted">{t('rawDiagram.none')}</span>
            ) : (
              <ul className="raw-diagram-names" aria-label={t('rawDiagram.participantsList')}>
                {data.participants.map((p) => (
                  <li key={p.id || p.label}>
                    {p.label}
                    {p.id && p.id !== p.label ? <span className="muted mono small"> ({p.id})</span> : null}
                  </li>
                ))}
              </ul>
            )}
          </dd>
        </>
      ) : (
        <>
          <dt>{t('rawDiagram.elements', { count: data.elements.length })}</dt>
          <dd>
            {data.elements.length === 0 ? (
              <span className="muted">{t('rawDiagram.none')}</span>
            ) : (
              <ul className="raw-diagram-names" aria-label={t('rawDiagram.elementsList')}>
                {data.elements.map((name) => (
                  <li key={name}>{name}</li>
                ))}
              </ul>
            )}
          </dd>
        </>
      )}
    </dl>
  )
}

export function RawDiagramPage({
  spaceId,
  branchId,
  slug,
  path,
  onBack,
}: {
  spaceId: string
  branchId: string
  slug: string
  /** Chemin de la copie sous `raw/diagrams/`. */
  path: string
  onBack: () => void
}) {
  const { t } = useTranslation()
  const [tab, setTab] = useState<'render' | 'source'>('render')
  const diagram = useQuery({
    queryKey: ['rawDiagram', spaceId, branchId, slug, path],
    queryFn: () => api.getRawDiagram(spaceId, branchId, slug, path),
    staleTime: STALE_MS,
    retry: false,
  })
  const data = diagram.data
  return (
    <div className="raw-exclusive">
      <div className="raw-exclusive-nav">
        <button type="button" className="btn btn-sm" onClick={onBack}>
          {t('rawBackToTiles')}
        </button>
      </div>
      {diagram.isLoading ? (
        <p aria-busy="true">
          <span className="spinner" aria-hidden="true" /> {t('rawLoading')}
        </p>
      ) : data ? (
        <section className="panel raw-diagram">
          <header className="oas-head">
            <span className={`raw-glyph raw-glyph-diagram raw-glyph-${data.format}`}>
              {DIAGRAM_GLYPHS[data.format]}
            </span>
            <div>
              <h2>{data.title || diagramName(data)}</h2>
              <div className="mono small muted">
                {t(`rawFamily.${data.format}`)} · {t('rawDiagram.from', { source: data.origin })}
              </div>
            </div>
          </header>
          {/* « Exposer dans la carto » (Gael, 19/12/2026) : une séquence collectée devient
              une séquence de la cartographie, rangée dans un domaine ; badges « Exposé ». */}
          {data.kind === 'sequence' ? (
            <ExposeSequenceInCarto
              spaceId={spaceId}
              branchId={branchId}
              diagram={{
                source: slug,
                path,
                label: data.title || diagramName(data),
                name: proposedSequenceName(data),
                where: `${slug} / ${data.block > 1 ? `${data.origin} #${data.block}` : data.origin}`,
              }}
            />
          ) : null}
          {data.error ? (
            // Mal formé : la cause, comme au compte rendu de la collecte ; le texte
            // reste lisible dans l'onglet « Texte source ».
            <p className="text-danger" role="status">
              {t('rawDiagram.invalid', {
                cause: t(`collectCause.${data.error}`, { defaultValue: data.error }),
              })}
              {data.error_detail ? <span className="mono small"> {data.error_detail}</span> : null}
            </p>
          ) : null}
          <DiagramFacts data={data} />
          <div className="tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'render'}
              className={`tab${tab === 'render' ? ' active' : ''}`}
              onClick={() => setTab('render')}
            >
              {t('rawDiagram.tabRender')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'source'}
              className={`tab${tab === 'source' ? ' active' : ''}`}
              onClick={() => setTab('source')}
            >
              {t('rawDiagram.tabSource')}
            </button>
          </div>
          {tab === 'source' ? (
            <SourceText text={data.text} label={data.title || path} />
          ) : data.format === 'mermaid' && CLASS_KINDS.has(data.kind) && !data.error ? (
            <ClassDiagram
              mermaid={withoutFrontMatter(data.text)}
              extend={null}
              label={t('rawDiagram.classRender', { name: data.title || diagramName(data) })}
              readOnly
            />
          ) : data.format === 'mermaid' && data.kind === 'zenuml' ? (
            // ZenUML est une extension de Mermaid absente de la bibliothèque embarquée : le
            // dessin échouerait toujours. Le dire, et montrer le texte (Gael, 13/12/2026).
            <>
              <p className="muted" role="note">
                {t('rawDiagram.zenumlUnsupported')}
              </p>
              <SourceText text={data.text} label={data.title || path} />
            </>
          ) : data.format === 'mermaid' ? (
            <MermaidDiagram source={data.text} />
          ) : data.kind === 'class' && !data.error ? (
            <PlantUmlClassDiagram
              text={data.text}
              label={t('rawDiagram.classRender', { name: data.title || diagramName(data) })}
            />
          ) : data.kind === 'sequence' && !data.error ? (
            <PlantUmlSequenceDiagram text={data.text} />
          ) : (
            // Tout autre genre PlantUML, ou une classe ou une séquence mal formée : le moteur
            // officiel. Les rendus de séquence et de classes restent ceux d'avant (ticket
            // 035c5fe0 : ne pas les remplacer).
            <PlantUmlDiagram
              text={data.text}
              origin={data.origin}
              includes={data.includes ?? NO_INCLUDES}
              missingIncludes={data.missing_includes ?? NO_PATHS}
              label={t('rawDiagram.classRender', { name: data.title || diagramName(data) })}
            />
          )}
        </section>
      ) : (
        <ErrorList messages={errorMessages(t, diagram.error)} />
      )}
    </div>
  )
}
