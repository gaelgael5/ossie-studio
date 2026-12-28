import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { EnrichScope, EnrichValues } from '../apiClient'
import { errorMessages } from '../errors'
import { useFormEdits } from '../formEdits'
import { ErrorList } from './ErrorList'
import { UnsavedCloseDialog } from '../referentiels/unsaved'

// Enrichissement d'un asset (clés x- humaines : nom métier, description métier,
// concept, étiquettes), sur l'objet et chacun de ses champs. Partagé par la page
// Curation et l'aperçu de l'explorateur raw (où l'asset se gère désormais).
//
// Bug C11 (cause commune n° 4, ticket 83b95514) : le panneau ne garde que ce que la
// personne a modifié, portée par portée et clé par clé (`useFormEdits`). Un champ exposé
// ailleurs pendant la saisie apparaît, et « Enregistrer » n'envoie que les clés modifiées
// (le serveur n'écrit que les clés reçues) : il ne réécrit plus les autres avec des
// valeurs lues à la première frappe.

type ScopeKey = 'business_name' | 'description' | 'concept' | 'tags'
const KEYS: ScopeKey[] = ['business_name', 'description', 'concept', 'tags']

// Une saisie se repère par sa portée (`''` : l'objet) et sa clé.
const SEP = '\u0000'
const slot = (scope: string, key: ScopeKey) => `${scope}${SEP}${key}`

function _shown(scope: EnrichScope, key: ScopeKey): string {
  return key === 'tags' ? scope.tags.join(', ') : scope[key]
}

function _sent(key: ScopeKey, value: string): EnrichValues[ScopeKey] {
  return key === 'tags'
    ? value
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
    : value
}

/** Le corps d'enregistrement : les seules portées et clés modifiées, des portées encore lues. */
function _body(edits: Partial<Record<string, string>>, scopes: EnrichScope[]) {
  const known = new Set(scopes.map((s) => s.name))
  let obj: Partial<EnrichValues> | null = null
  const fields: Record<string, Partial<EnrichValues>> = {}
  for (const [at, value] of Object.entries(edits)) {
    const [scope, key] = at.split(SEP) as [string, ScopeKey]
    // Un champ disparu pendant la saisie : rien n'est envoyé pour lui.
    if (!known.has(scope)) continue
    const values = scope === '' ? (obj ??= {}) : (fields[scope] ??= {})
    Object.assign(values, { [key]: _sent(key, value ?? '') })
  }
  return { obj, fields }
}

export function EnrichPanel({
  spaceId,
  branchId,
  slug,
  path,
  onClose,
  onSaved,
}: {
  spaceId: string
  branchId: string
  slug: string
  path: string
  onClose: () => void
  onSaved: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [messages, setMessages] = useState<string[]>([])
  const queryKey = ['enrichment', spaceId, branchId, slug, path]
  const view = useQuery({
    queryKey,
    queryFn: () => api.getEnrichment(spaceId, branchId, slug, path),
    retry: false,
  })

  const scopes = useMemo<EnrichScope[]>(() => (view.data ? [view.data.object, ...view.data.fields] : []), [view.data])
  const read = useMemo(
    () => Object.fromEntries(scopes.flatMap((s) => KEYS.map((k) => [slot(s.name, k), _shown(s, k)]))) as Record<string, string>,
    [scopes],
  )
  const form = useFormEdits(read)

  const save = useMutation({
    mutationFn: async () => {
      const sent = form.sending()
      const { obj, fields } = _body(sent, scopes)
      await api.enrichAsset(spaceId, branchId, slug, { path, obj, fields })
      return sent
    },
    onSuccess: async (sent) => {
      setMessages([])
      // La lecture d'abord, puis seulement ce qui est parti cesse d'attendre : le champ ne
      // montre pas un instant l'ancienne valeur, et une frappe faite pendant l'envoi reste.
      await queryClient.invalidateQueries({ queryKey, exact: true })
      form.settle(sent)
      onSaved()
    },
    onError: (err) => setMessages(errorMessages(t, err)),
  })

  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : « Annuler » ferme
  // le panneau, et avec lui la saisie ; une valeur qui diffère de la lecture (`form.dirty`)
  // fait d'abord demander. Le panneau n'est monté qu'avec le droit d'écrire.
  const [confirming, setConfirming] = useState(false)
  const requestClose = () => (form.dirty ? setConfirming(true) : onClose())
  const saveAndClose = () => {
    setConfirming(false)
    // Un échec garde le panneau ouvert, avec la saisie et le message.
    save.mutate(undefined, { onSuccess: () => onClose() })
  }

  const update = (name: string, key: ScopeKey, value: string) => form.set(slot(name, key), value)
  const value = (name: string, key: ScopeKey) => form.values[slot(name, key)] ?? ''

  const editor = (scope: EnrichScope, label: string) => {
    // Bug f578d601 : la description lue dans la source (commentaire Snowflake…) est
    // montrée avec sa valeur et marquée « de la source », comme dans la Curation ; elle
    // n'est jamais recopiée dans le champ (une description rédigée la remplace).
    const fromSource = typeof scope.readonly.description === 'string' ? scope.readonly.description.trim() : ''
    const readonlyKeys = Object.keys(scope.readonly).filter((k) => !(k === 'description' && fromSource))
    return (
      <div key={scope.name || '(object)'} className="panel stack stack-tight">
        <p className="panel-label">{label}</p>
        <div className="stack stack-tight">
          <input
            className="input"
            value={value(scope.name, 'business_name')}
            onChange={(e) => update(scope.name, 'business_name', e.target.value)}
            placeholder={t('enrichBusinessName')}
            aria-label={t('enrichBusinessName')}
          />
          <input
            className="input"
            value={value(scope.name, 'description')}
            onChange={(e) => update(scope.name, 'description', e.target.value)}
            placeholder={fromSource || t('enrichDescription')}
            aria-label={t('enrichDescription')}
          />
          {fromSource ? (
            <p className="muted small" title={t('curationFromSourceHint')}>
              <span className="badge">{t('curationFromSource')}</span> {t('curationFromSourceLabel')} {fromSource}
            </p>
          ) : null}
          <input
            className="input"
            value={value(scope.name, 'concept')}
            onChange={(e) => update(scope.name, 'concept', e.target.value)}
            placeholder={t('enrichConcept')}
            aria-label={t('enrichConcept')}
          />
          <input
            className="input"
            value={value(scope.name, 'tags')}
            onChange={(e) => update(scope.name, 'tags', e.target.value)}
            placeholder={t('enrichTags')}
            aria-label={t('enrichTags')}
          />
        </div>
        {readonlyKeys.length > 0 ? (
          <p className="muted small">
            {t('enrichReadonly')}: {readonlyKeys.join(', ')}
          </p>
        ) : null}
      </div>
    )
  }

  return (
    <div className="panel stack">
      <p className="panel-label">{t('enrichTitle', { title: view.data?.title ?? path })}</p>
      <ErrorList messages={messages} />
      {view.data ? (
        <>
          {editor(view.data.object, t('enrichObjectScope'))}
          {view.data.fields.map((field) => editor(field, field.name))}
          <div className="row">
            <button type="button" className="btn btn-primary" onClick={() => save.mutate()} disabled={save.isPending}>
              {t('enrichSave')}
            </button>
            <button type="button" className="btn" onClick={requestClose}>
              {t('cancel')}
            </button>
          </div>
        </>
      ) : (
        <p className="muted">{t('loading')}</p>
      )}
      {confirming ? (
        <UnsavedCloseDialog
          label={t('enrichTitle', { title: view.data?.title ?? path })}
          saving={save.isPending}
          onStay={() => setConfirming(false)}
          onDiscard={onClose}
          onSave={saveAndClose}
        />
      ) : null}
    </div>
  )
}

