import { useId, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { companionKeysApi } from '../../apiClient'
import type { CompanionPersonalKeyLine, CompanionPersonalKeyState, MyCompanionPersonalKeys } from '../../apiClient'
import { errorMessages } from '../../errors'
import { isComposing } from '../../keyboard'
import { BusyButton } from '../../components/BusyButton'
import { ErrorList } from '../../components/ErrorList'

// Section « Mes clés de modèles » de la personnalisation (epic « Compagnons — lot 3 »,
// ticket cbcd24b2 ; Gael : « soit en mettre une à tout le monde soit laisser la
// possibilité aux utilisateurs de mettre la leur. […] la clé personnelle prime. »).
//
// Une ligne par connexion qui permet les clés personnelles, plus celles où j'ai encore
// une clé alors que l'administrateur a retiré la permission (je peux la supprimer).
// Comme la section des MCP, elle ne passe ni par le brouillon de la page ni par son
// bouton « Enregistrer » : chaque geste s'applique tout de suite, par ses propres routes.
// Elle vit dans le formulaire de la page : boutons `type="button"`, et Entrée reprise.
//
// Règle de sécurité : la clé saisie ne vit que dans le champ, jusqu'à l'envoi ; le champ
// est vidé dès que le serveur l'a rangée, et rien ne la réaffiche (le serveur ne la rend
// jamais, il dit seulement qu'il y en a une).

const QUERY_KEY = ['companion-personal-keys']

const STATE_LABEL: Record<CompanionPersonalKeyState, string> = {
  none: 'companionKeysStateNone',
  active: 'companionKeysStateActive',
  withdrawn: 'companionKeysStateWithdrawn',
  address_changed: 'companionKeysStateAddressChanged',
}

const STATE_BADGE: Record<CompanionPersonalKeyState, string> = {
  none: 'badge-muted',
  active: 'badge-ok',
  withdrawn: 'badge-warn',
  address_changed: 'badge-warn',
}

export function PersonalKeysSection() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const mine = useQuery({ queryKey: QUERY_KEY, queryFn: companionKeysApi.mine })
  const changed = (next: MyCompanionPersonalKeys) => queryClient.setQueryData(QUERY_KEY, next)
  const lines = mine.data?.connections ?? []
  // Une section qui n'a rien à montrer ne rend rien (`sections.ts`) : aucune connexion
  // ne permet les clés personnelles, et je n'en ai aucune d'enregistrée.
  if (!mine.error && lines.length === 0) return null
  const title = t('companionKeysTitle')
  return (
    <section className="page-section stack" aria-label={title}>
      <div className="section-head">
        <h2 className="section-title">{title}</h2>
      </div>
      <p className="muted small">{t('companionKeysIntro')}</p>
      <ErrorList messages={mine.error ? errorMessages(t, mine.error) : []} />
      {lines.map((line) => (
        <KeyLine key={line.connection_id} line={line} max={mine.data?.limits.key} onChanged={changed} />
      ))}
    </section>
  )
}

function KeyLine({
  line,
  max,
  onChanged,
}: {
  line: CompanionPersonalKeyLine
  max: number | undefined
  onChanged: (next: MyCompanionPersonalKeys) => void
}) {
  const { t } = useTranslation()
  const id = useId()
  const [key, setKey] = useState('')
  const [notice, setNotice] = useState('')
  const [confirming, setConfirming] = useState(false)
  const save = useMutation({
    mutationFn: () => companionKeysApi.save(line.connection_id, key.trim()),
    onSuccess: (next) => {
      setKey('')
      setNotice(t('companionKeysSaved', { label: line.label }))
      onChanged(next)
    },
  })
  // La clé saisie si j'en tape une, sinon la clé enregistrée (le serveur la relit).
  const probe = useMutation({ mutationFn: () => companionKeysApi.probe(line.connection_id, key.trim()) })
  const remove = useMutation({
    mutationFn: () => companionKeysApi.remove(line.connection_id),
    onSuccess: (next) => {
      setConfirming(false)
      setNotice(t('companionKeysDeleted', { label: line.label }))
      probe.reset()
      onChanged(next)
    },
  })
  const typed = key.trim() !== ''
  const sendKey = () => {
    if (!typed || save.isPending) return
    setNotice('')
    save.mutate()
  }
  const errors = [save.error, remove.error, probe.error].flatMap((e) => (e ? errorMessages(t, e) : []))
  const models = probe.data?.models
  return (
    <div className="panel stack" role="group" aria-label={line.label}>
      <div className="panel-head">
        <h3 className="panel-title">{line.label}</h3>
        <span className={`badge ${STATE_BADGE[line.state]}`}>{t(STATE_LABEL[line.state])}</span>
      </div>
      <p className="muted small mono">{line.base_url}</p>
      {line.state === 'withdrawn' ? <p className="small">{t('companionKeysWithdrawnHint')}</p> : null}
      {line.state === 'address_changed' ? <p className="small">{t('companionKeysAddressChangedHint')}</p> : null}
      {notice ? (
        <p role="status" className="info-note">
          {notice}
        </p>
      ) : null}
      <ErrorList messages={errors} />
      {line.allowed ? (
        <div className="field">
          <label className="field-label" htmlFor={`${id}-key`}>
            {t(line.has_key ? 'companionKeysKeyReplace' : 'companionKeysKey')}
          </label>
          <div className="field-inline">
            <input
              id={`${id}-key`}
              className="input"
              type="password"
              autoComplete="off"
              maxLength={max}
              value={key}
              onChange={(e) => {
                setKey(e.target.value)
                probe.reset()
              }}
              onKeyDown={(e) => {
                // Entrée enregistre la clé, sans envoyer le formulaire de la page ; pas
                // pendant une composition, où elle valide les caractères (61153ea5).
                if (e.key !== 'Enter' || isComposing(e)) return
                e.preventDefault()
                sendKey()
              }}
            />
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={save.isPending}
              busyText={t('companionKeysBusy')}
              disabled={!typed}
              onClick={sendKey}
            >
              {t('companionKeysSave')}
            </BusyButton>
            <BusyButton
              type="button"
              className="btn btn-sm"
              busy={probe.isPending}
              busyText={t('companionKeysTestBusy')}
              // Rien à éprouver sans clé saisie ni clé utilisable enregistrée.
              disabled={!typed && line.state !== 'active'}
              onClick={() => probe.mutate()}
            >
              {t('companionKeysTest')}
            </BusyButton>
          </div>
          <span className="field-hint">{t('companionKeysKeyHint')}</span>
        </div>
      ) : null}
      {models ? (
        models.length > 0 ? (
          <div className="stack-tight">
            <span className="small">{t('companionKeysModels', { count: models.length })}</span>
            <ul className="small mono">
              {models.map((m) => (
                <li key={m.id}>{m.id}</li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="small">{t('companionKeysNoModels')}</p>
        )
      ) : null}
      {line.has_key ? (
        confirming ? (
          <div className="stack stack-tight" role="alert">
            <span>{t('companionKeysDeleteConfirm', { label: line.label })}</span>
            <span className="actions">
              <BusyButton
                type="button"
                className="btn btn-sm btn-danger"
                busy={remove.isPending}
                busyText={t('companionKeysBusy')}
                onClick={() => remove.mutate()}
              >
                {t('confirmDelete')}
              </BusyButton>
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                {t('cancel')}
              </button>
            </span>
          </div>
        ) : (
          <div className="row">
            <button type="button" className="btn btn-sm btn-danger" onClick={() => setConfirming(true)}>
              {t('companionKeysDelete')}
            </button>
          </div>
        )
      ) : null}
    </div>
  )
}
