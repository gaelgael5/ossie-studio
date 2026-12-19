import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoAttachAdmitted } from '../apiClient'
import { errorMessages } from '../errors'
import { asciiLower } from '../slug'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { Dialog } from './DialogParts'
import { keyFromName } from './RelateDialog'
import { GeneratedKeyField, useKeyRuleActive } from './GeneratedKey'
import { CREATE, cartoKind, gestureState, useKindRights } from '../kindRights'

// La fenêtre « Rattacher l'élément à un objet » des éditeurs BPMN et DMN (ticket
// 3a4044cb, Gael : « il faudrait plutôt une fenêtre dans laquelle on voit la liste de
// rôle et de type spécialisé et constater qu'elle est vide. Comme ça l'utilisateur
// comprend qu'il a besoin de rôle. De plus dans la fenêtre on donne la possibilité de
// créer un nouveau rôle métier »). Avant, une liste vide ne disait que « aucun objet ».
// Les objets sont rangés par type admis, un type sans objet reste visible, et
// « + Nouveau » crée l'objet dans le brouillon puis le choisit aussitôt.

const KEY_FORMAT = /^[A-Z0-9]+(?:-[A-Z0-9]+)*$/

type Choice = { cle: string; nom: string; type: string }

// Ticket 40834922 : une clé n'est unique que dans son type (ticket 421832ee). Le choix est
// retenu par `type/CLÉ` : par la clé seule, cliquer « role-externe/DUPONT » surlignait
// aussi « role/DUPONT » et rendait le premier des deux à l'éditeur.
const choiceId = (c: { cle: string; type: string }) => `${c.type}/${c.cle}`

/** L'objet déjà rattaché, présélectionné. L'éditeur BPMN donne `type/CLÉ` depuis
 *  urban-bpmn 0.5.0 (ticket 0ca0822e) ; l'éditeur DMN ne donne encore que la clé :
 *  présente dans plusieurs types, rien n'est présélectionné plutôt qu'un objet au hasard. */
function initialChoice(choices: Choice[], current?: { cle: string; type?: string }): string {
  if (!current) return ''
  // Un type absent de la liste (objet retypé, fichier venu d'un autre espace) ne désigne
  // rien : repli sur la clé seule, comme le serveur pour retrouver un objet.
  const exact = current.type ? choiceId({ cle: current.cle, type: current.type }) : ''
  if (exact && choices.some((c) => choiceId(c) === exact)) return exact
  // Un élément posé depuis la boîte à outils BPMN porte `type/CLÉ` quand sa clé est
  // ambiguë (`process_tools.tool_key`) : c'est déjà l'identifiant voulu.
  if (current.cle.includes('/')) return current.cle
  const same = choices.filter((c) => c.cle === current.cle)
  return same.length === 1 ? choiceId(same[0]!) : ''
}

export function AttachDialog<T extends Choice>({
  spaceId,
  branchId,
  choices: initial,
  admitted,
  current,
  canCreate,
  reload,
  onChoose,
  onCancel,
}: {
  spaceId: string
  branchId: string
  choices: T[]
  admitted: CartoAttachAdmitted
  /** L'objet déjà rattaché ; son type quand l'éditeur le donne (DMN), sinon la clé seule. */
  current?: { cle: string; type?: string }
  /** Droit d'écrire dans la cartographie : « + Nouveau » n'apparaît pas sans lui. */
  canCreate: boolean
  /** Relit les objets rattachables, l'objet créé compris (il doit avoir leur forme). */
  reload: () => Promise<T[]>
  onChoose: (chosen: T) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [choices, setChoices] = useState(initial)
  const [search, setSearch] = useState('')
  const [chosen, setChosen] = useState(() => initialChoice(initial, current))
  const [creating, setCreating] = useState(false)
  // Droit « créer » par type (ticket e33f145d) : un type interdit reste proposé, grisé
  // avec la raison au survol (Gael, 06/12/2026 : dans les diagrammes, griser, pas masquer).
  const can = useKindRights(spaceId)
  const creatable = (slug: string) => can(cartoKind(slug, false), CREATE)
  const newGesture = gestureState(t, { allowed: admitted.types.some((ty) => creatable(ty.slug)) })
  const [type, setType] = useState((admitted.types.find((ty) => creatable(ty.slug)) ?? admitted.types[0])?.slug ?? '')
  const [name, setName] = useState('')
  const [typedKey, setTypedKey] = useState<string | null>(null)
  const needle = asciiLower(search.trim())
  const matches = (c: Choice) => !needle || asciiLower(`${c.nom} ${c.cle}`).includes(needle)
  const picked = choices.find((c) => choiceId(c) === chosen)
  // Tous les objets admis (DMN, ticket 43d5f5f4) : la liste de tous les types ArchiMate
  // ferait une phrase illisible, on dit « n'importe quel objet ».
  const kinds = admitted.tous ? t('cartoAttachAnyKind') : admitted.archimate.map((a) => a.label).join(t('cartoAttachOr'))
  const archimateLabel = (name: string) => admitted.archimate.find((a) => a.name === name)?.label ?? name
  // La clé est unique dans son type : celles déjà prises par les objets de ce type.
  const taken = new Set(choices.filter((c) => c.type === type).map((c) => c.cle))
  // Identifiant généré (ticket bf0709ed) : un type à règle active ne fait pas saisir la clé ;
  // le champ montre l'aperçu de la formule, la création l'envoie vide et retient celle écrite.
  const ruleActive = useKeyRuleActive(spaceId, branchId, creating ? type : null)
  const generated = ruleActive === true
  const key = generated ? '' : typedKey ?? keyFromName(name, taken)
  const keyError = !key ? null : !KEY_FORMAT.test(key) ? t('cartoKeyFormat') : taken.has(key) ? t('cartoKeyTaken') : null
  const create = useMutation({
    mutationFn: async () => {
      const saved = await api.createCartoObject(spaceId, branchId, { key, type, name: name.trim(), documentation: '', properties: {} })
      return { fresh: await reload(), written: saved.key ?? key }
    },
    onSuccess: async ({ fresh, written }) => {
      // Les éditeurs ne sont pas relus (le dessin en cours serait perdu) : seulement les
      // listes d'objets et le brouillon.
      await Promise.all(
        ['carto-objects', 'carto-types', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
      )
      setChoices(fresh)
      const made = fresh.find((c) => c.cle === written && c.type === type)
      if (made) onChoose(made)
    },
  })
  // Un objet d'un type que la liste des types ne connaît pas (ne devrait pas arriver) :
  // rangé à part plutôt que perdu.
  const known = new Set(admitted.types.map((ty) => ty.slug))
  const strays = choices.filter((c) => !known.has(c.type) && matches(c))
  const option = (c: Choice) => (
    <li key={choiceId(c)}>
      <button
        type="button"
        role="option"
        aria-selected={choiceId(c) === chosen}
        className={`carto-pick${choiceId(c) === chosen ? ' active' : ''}`}
        onClick={() => setChosen(choiceId(c))}
      >
        <span>{c.nom}</span>
        <span className="mono muted small">{c.cle}</span>
      </button>
    </li>
  )
  return (
    <Dialog title={t('cartoBpmnAttachTitle')} onClose={onCancel}>
      <p className="muted">
        {admitted.tous ? t('cartoAttachExpectsAny') : kinds ? t('cartoAttachExpects', { kinds }) : t('cartoBpmnAttachNone')}
      </p>
      {kinds && !admitted.tous && admitted.types.length === 0 ? (
        <p className="carto-model-warn">
          {t('cartoAttachNoType', { kinds })} <Link to="/cartographie/types">{t('cartoAttachTypesLink')}</Link>
        </p>
      ) : null}
      {admitted.types.length > 0 || choices.length > 0 ? (
        <>
          {choices.length > 0 ? (
            <input
              type="search"
              className="input"
              aria-label={t('cartoObjectSearch')}
              placeholder={t('cartoObjectSearch')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          ) : null}
          <div className="stack carto-attach-groups" role="listbox" aria-label={t('cartoBpmnAttachTitle')}>
            {admitted.types.map((ty) => {
              const own = choices.filter((c) => c.type === ty.slug)
              const shown = own.filter(matches)
              return (
                <section key={ty.slug} aria-label={ty.title} className="carto-attach-group">
                  <h3 className="carto-detail-title">
                    {ty.title} <span className="muted small">{`${archimateLabel(ty.archimate)} · ${t('cartoAttachCount', { count: own.length })}`}</span>
                  </h3>
                  {own.length === 0 ? (
                    <p className="empty-note">{t('cartoAttachTypeEmpty')}</p>
                  ) : shown.length === 0 ? (
                    <p className="muted small">{t('cartoAttachNoMatch')}</p>
                  ) : (
                    <ul className="carto-pick-list">{shown.map(option)}</ul>
                  )}
                </section>
              )
            })}
            {strays.length > 0 ? <ul className="carto-pick-list">{strays.map(option)}</ul> : null}
          </div>
        </>
      ) : null}
      {canCreate && admitted.types.length > 0 ? (
        creating ? (
          <section className="stack carto-attach-new" aria-label={t('cartoAttachNewTitle')}>
            <h3 className="carto-detail-title">{t('cartoAttachNewTitle')}</h3>
            {admitted.types.length > 1 ? (
              <label className="stack">
                {t('cartoAttachNewType')}
                <select className="select" value={type} onChange={(e) => setType(e.target.value)}>
                  {admitted.types.map((ty) => (
                    <option key={ty.slug} value={ty.slug} disabled={!creatable(ty.slug)}>
                      {`${ty.title} (${archimateLabel(ty.archimate)})`}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {/* Règle commune des créations : le nom d'abord, la clé en découle et reste corrigeable. */}
            <label className="stack">
              {t('cartoAttachNewName')}
              <input className="input" value={name} autoFocus onChange={(e) => setName(e.target.value)} />
            </label>
            {generated ? (
              <div className="field">
                <label className="field-label" htmlFor="carto-attach-key">
                  {t('cartoKey')} 🔒
                </label>
                <GeneratedKeyField id="carto-attach-key" spaceId={spaceId} branchId={branchId} typeSlug={type} draft={{ name: name.trim(), properties: {} }} />
              </div>
            ) : (
              <label className="stack">
                {t('cartoKey')}
                <input
                  className="input mono"
                  value={key}
                  onChange={(e) => setTypedKey(e.target.value.toUpperCase())}
                  onBlur={() => typedKey === '' && setTypedKey(null)}
                />
              </label>
            )}
            {keyError ? <p className="field-error">{keyError}</p> : null}
            <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
            <div className="row">
              <button type="button" className="btn" onClick={() => setCreating(false)}>
                {t('cancelEdit')}
              </button>
              <BusyButton
                type="button"
                className="btn btn-primary"
                busy={create.isPending}
                busyText={t('cartoAttachNewBusy')}
                disabled={!name.trim() || (!key && !generated) || ruleActive === undefined || Boolean(keyError) || !type || !creatable(type)}
                onClick={() => create.mutate()}
              >
                {t('cartoAttachNewConfirm')}
              </BusyButton>
            </div>
          </section>
        ) : (
          <div className="row">
            <button
              type="button"
              className="btn btn-sm"
              disabled={newGesture.disabled}
              title={newGesture.reason ?? undefined}
              onClick={() => setCreating(true)}
            >
              {t('cartoAttachNew', { kind: admitted.types.length === 1 ? admitted.types[0].title : kinds })}
            </button>
          </div>
        )
      ) : null}
      <div className="row modal-foot">
        <button type="button" className="btn" onClick={onCancel}>
          {t('cancelEdit')}
        </button>
        <button type="button" className="btn btn-primary" disabled={!picked} onClick={() => picked && onChoose(picked)}>
          {t('cartoProcessAttachConfirm')}
        </button>
      </div>
    </Dialog>
  )
}
