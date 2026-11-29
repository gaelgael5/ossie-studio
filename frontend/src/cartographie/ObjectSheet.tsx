import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoObjectDetail } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import type { FieldProblems } from '../referentiels/ValuePanel'
import { useUnsaved } from '../referentiels/unsaved'
import { FIELD_CODES } from './CartoObjectPage'
import { missingRequired } from './FoldedProperties'
import type { Props } from './FoldedProperties'
import { PropertyGrid, objectColor } from './PropertyGrid'

// La fiche d'un objet dans le panneau de droite de l'onglet « Résumé » d'un type
// (ticket 83c2cf15) : elle remplace le YAML brut de l'objet sélectionné, toujours
// accessible par le bouton « YAML ». En-tête sobre (pastille de couleur, nom, clé,
// documentation atténuée), puis les propriétés en grille, éditables en place ;
// le nom et la documentation s'éditent sur la fiche complète.

function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

export const SHEET_ID = 'carto-object-sheet'

export function ObjectSheet({
  spaceId,
  branchId,
  detail,
  readOnly,
}: {
  spaceId: string
  branchId: string
  detail: CartoObjectDetail
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [properties, setProperties] = useState<Props>(detail.properties)
  const [opened, setOpened] = useState<string[]>([])
  const [yaml, setYaml] = useState(false)
  // L'objet relu (enregistré ailleurs, autre objet) remplace la saisie en mémoire.
  const [shown, setShown] = useState(detail)
  if (shown !== detail && (shown.ref !== detail.ref || !same(shown.properties, detail.properties))) {
    setShown(detail)
    setProperties(detail.properties)
    setOpened([])
  }
  const schema = detail.schema
  const missing = missingRequired(schema, properties)
  const changed = [...new Set([...Object.keys(properties), ...Object.keys(detail.properties)])].filter(
    (p) => !same(properties[p], detail.properties[p]),
  ).length
  const save = useMutation({
    mutationFn: () => api.saveCartoObject(spaceId, branchId, detail.ref, { name: detail.name, documentation: detail.documentation, properties }),
    onSuccess: async (saved) => {
      queryClient.setQueryData(['carto-object', spaceId, branchId, saved.ref], saved)
      await Promise.all(['carto-objects', 'carto-types', 'carto-type', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
    },
  })
  useUnsaved(SHEET_ID, { label: detail.name, dirty: !readOnly && changed > 0, saveable: missing.length === 0 }, () => save.mutateAsync(), () => {
    setProperties(detail.properties)
    setOpened([])
  })
  const serverProblems =
    save.error instanceof ApiRequestError && Array.isArray(save.error.body.error_args?.problems)
      ? (save.error.body.error_args.problems as { code: string; field: string }[])
      : []
  const problems: FieldProblems = new Map()
  for (const p of missing) problems.set(p, ['value_required'])
  for (const p of serverProblems) if (p.field && FIELD_CODES[p.code]) problems.set(p.field, [FIELD_CODES[p.code]])
  const color = objectColor(schema, properties)
  const counter = [
    changed > 0 ? t('cartoChangedFields', { count: changed }) : '',
    problems.size > 0 ? t('cartoErrorsCount', { count: problems.size }) : '',
  ]
    .filter(Boolean)
    .join(' · ')
  return (
    <section className="panel stack pg-sheet" aria-label={t('pgSheet', { name: detail.name })}>
      <div className="pg-sheet-head">
        <div className="pg-sheet-title">
          {color ? <span className="pg-swatch" style={{ background: color }} aria-hidden="true" /> : null}
          <h3>{detail.name}</h3>
          <span className="pg-key mono">{detail.key}</span>
        </div>
        <button type="button" className={yaml ? 'btn btn-sm active' : 'btn btn-sm'} aria-pressed={yaml} onClick={() => setYaml(!yaml)}>
          {t('pgYaml')}
        </button>
      </div>
      {detail.documentation ? <p className="pg-doc">{detail.documentation}</p> : null}
      {yaml ? (
        <pre className="code-block carto-type-object-yaml" aria-label={t('cartoTypeObjectYaml', { key: detail.key })}>
          {detail.yaml ?? ''}
        </pre>
      ) : schema ? (
        <PropertyGrid
          schema={schema}
          values={properties}
          saved={detail.properties}
          categories={detail.categories}
          opened={opened}
          readOnly={readOnly}
          problems={problems}
          onChange={setProperties}
          onOpen={(p) => setOpened((list) => [...list, p])}
        />
      ) : (
        <p className="muted">{t('cartoNoProperties')}</p>
      )}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {!readOnly && (changed > 0 || problems.size > 0) ? (
        <div className="row pg-sheet-foot">
          <span className="carto-changed">{counter}</span>
          <button
            type="button"
            className="btn btn-sm"
            disabled={changed === 0}
            onClick={() => {
              setProperties(detail.properties)
              setOpened([])
              save.reset()
            }}
          >
            {t('refCancel')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-sm btn-primary"
            busy={save.isPending}
            busyText={t('refSaveBusy')}
            disabled={changed === 0 || missing.length > 0}
            onClick={() => save.mutate()}
          >
            {t('refSave')}
          </BusyButton>
        </div>
      ) : null}
    </section>
  )
}
