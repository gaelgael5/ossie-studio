import { type JsonSchema, SchemaFieldsEditor, en, fr } from 'jsonjoy-builder'
import 'jsonjoy-builder/styles.css'
import { Suspense, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { SplitPane } from '../components/SplitPane'
import { useTranslation } from 'react-i18next'

import type { Parsed } from './modelRules'
import { markPicked, markPickedPath, pickedField, pickedPath } from './fieldPicker'
import { lazyChunk } from '../lazyChunk'

// Monaco ne se charge qu'à l'ouverture de l'onglet Modèle (comme dans Miles).
const YamlEditor = lazyChunk(async () => {
  await import('./monaco')
  return import('./YamlEditor')
})

/**
 * L'éditeur de modèle repris de Miles (`portail/frontend/src/dataModels/SchemaEditor.tsx`) :
 * l'éditeur visuel JSONJoy à gauche, le YAML dans Monaco à droite, sur le même modèle en
 * mémoire. Le parent tient le texte et sa lecture ; rien n'est écrit ici.
 *
 * Repris tel quel par la fenêtre d'édition d'un type de cartographie (ticket
 * 5c39d4df) : `before` s'affiche au-dessus de l'éditeur visuel (propriétés de base
 * en lecture seule), `yamlActions` à côté du titre du YAML.
 *
 * Avec `inspector` (ticket 053d7451), la partie droite porte deux onglets,
 * « Inspecteur » et « YAML » ; l'onglet choisi est retenu d'une visite à l'autre.
 * `onPick` reçoit la propriété de premier niveau désignée dans l'éditeur visuel.
 */
export default function SchemaEditor({
  path,
  text,
  parsed,
  readOnly,
  onVisual,
  onYaml,
  visualTitle,
  before,
  after,
  yamlActions,
  splitId,
  inspector,
  picked = null,
  onPick,
  pickedPath: pickedNames = null,
  onPickPath,
}: {
  path: string
  text: string
  parsed: Parsed
  readOnly: boolean
  onVisual: (schema: Record<string, unknown>) => void
  onYaml: (text: string) => void
  visualTitle?: string
  before?: ReactNode
  /** Sous l'éditeur visuel (propriétés de base d'un type, ticket e2b9d7de). */
  after?: ReactNode
  yamlActions?: ReactNode
  /** Barre de séparation entre l'éditeur visuel et le YAML (ticket f74c8e74) :
   * l'identifiant de l'écran, sous lequel la largeur est retenue. */
  splitId?: string
  /** L'onglet « Inspecteur » de la partie droite, à côté du YAML. */
  inspector?: ReactNode
  /** La propriété sélectionnée dans l'éditeur visuel (trait de sélection). */
  picked?: string | null
  onPick?: (name: string) => void
  /** Le champ sélectionné à toute profondeur (noms de ses cartes, ticket f3363062) : la
   *  contrainte d'un champ des éléments d'une liste se règle dans l'Inspecteur. */
  pickedPath?: string[] | null
  onPickPath?: (path: string[]) => void
}) {
  const { t, i18n } = useTranslation()
  const visual = (
      <section aria-label={visualTitle ?? t('refModelVisual')} className={after ? 'schema-visual model-editor-with-after' : 'schema-visual'}>
        <h2>{visualTitle ?? t('refModelVisual')}</h2>
        {before}
        {parsed.ok ? (
          <FieldPicker picked={picked} onPick={onPick} pickedPath={pickedNames} onPickPath={onPickPath}>
            <SchemaFieldsEditor
              value={parsed.model as JsonSchema}
              onChange={(schema) => onVisual(schema as Record<string, unknown>)}
              readOnly={readOnly}
              locale={i18n.language.startsWith('fr') ? fr : en}
            />
          </FieldPicker>
        ) : (
          <p className="notice" role="note">
            {t('refModelUnreadable', { message: parsed.message })}
          </p>
        )}
        {after}
      </section>
  )
  const yaml = (
      <section aria-label={t('refModelYaml')}>
        <div className="row model-editor-head">
          <h2>{t('refModelYaml')}</h2>
          {yamlActions}
        </div>
        <Suspense fallback={<p className="muted">{t('loading')}</p>}>
          <YamlEditor path={path} value={text} onChange={onYaml} readOnly={readOnly} />
        </Suspense>
      </section>
  )
  const right = inspector ? <SideTabs id={splitId ?? 'schema'} inspector={inspector} yaml={yaml} /> : yaml
  if (splitId) return <SplitPane id={splitId} left={visual} right={right} />
  return (
    <div className="model-editor">
      {visual}
      {right}
    </div>
  )
}

/** L'éditeur visuel, où un clic ou un focus dans la carte d'une propriété la sélectionne. */
function FieldPicker({
  picked,
  onPick,
  pickedPath: pickedNames,
  onPickPath,
  children,
}: {
  picked: string | null
  onPick?: (name: string) => void
  pickedPath?: string[] | null
  onPickPath?: (path: string[]) => void
  children: ReactNode
}) {
  const root = useRef<HTMLDivElement>(null)
  // Après chaque rendu : la liste se redessine avec le schéma, le repère suit. Un champ
  // imbriqué choisi porte le repère lui-même (ticket f3363062), sinon sa propriété de
  // premier niveau, comme avant.
  useLayoutEffect(() => {
    if (!root.current || !onPick) return
    if (onPickPath && pickedNames && pickedNames.length > 1) markPickedPath(root.current, pickedNames)
    else markPicked(root.current, picked)
  })
  if (!onPick) return <>{children}</>
  const pick = (target: EventTarget | null) => {
    const name = root.current ? pickedField(target, root.current) : null
    if (name && name !== picked) onPick(name)
    const path = root.current && onPickPath ? pickedPath(target, root.current) : null
    if (path && onPickPath && path.join('\u0000') !== (pickedNames ?? []).join('\u0000')) onPickPath(path)
  }
  return (
    <div ref={root} className="schema-picker" onClickCapture={(e) => pick(e.target)} onFocusCapture={(e) => pick(e.target)}>
      {children}
    </div>
  )
}

type Side = 'inspector' | 'yaml'

function readSide(key: string): Side {
  try {
    return localStorage.getItem(key) === 'yaml' ? 'yaml' : 'inspector'
  } catch {
    return 'inspector'
  }
}

function writeSide(key: string, side: Side): void {
  try {
    localStorage.setItem(key, side)
  } catch {
    // Stockage indisponible (navigation privée…) : l'onglet vaut pour la visite.
  }
}

/** Les onglets « Inspecteur » et « YAML » de la partie droite. */
export function SideTabs({ id, inspector, yaml }: { id: string; inspector: ReactNode; yaml: ReactNode }) {
  const { t } = useTranslation()
  const key = `ossie.side.${id}`
  const [side, setSide] = useState<Side>(() => readSide(key))
  const choose = (next: Side) => {
    setSide(next)
    writeSide(key, next)
  }
  return (
    <div className="stack schema-side">
      <div className="tabs schema-side-tabs" role="tablist" aria-label={t('schemaSideTabs')}>
        {(['inspector', 'yaml'] as Side[]).map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            aria-selected={side === tab}
            className={`tab${side === tab ? ' active' : ''}`}
            onClick={() => choose(tab)}
          >
            {t(tab === 'inspector' ? 'schemaSideInspector' : 'refModelYaml')}
          </button>
        ))}
      </div>
      <div role="tabpanel" aria-label={t(side === 'inspector' ? 'schemaSideInspector' : 'refModelYaml')}>
        {side === 'inspector' ? inspector : yaml}
      </div>
    </div>
  )
}
