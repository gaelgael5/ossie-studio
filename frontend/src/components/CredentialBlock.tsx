import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { PersonalCredential } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from './ErrorList'

const STATUS_CLASS: Record<PersonalCredential['status'], string> = {
  a_saisir: 'text-warn',
  jamais_teste: 'text-warn',
  valide: 'text-ok',
  refuse: 'text-danger',
}

/** L'ancre du jeton personnel dans la fiche de l'espace : `/spaces/<id>#mon-identifiant`. */
export const CREDENTIAL_ANCHOR = 'mon-identifiant'

// Mon identifiant personnel pour la forge de l'espace : je ne saisis que mon
// jeton (forge et URL viennent de la connexion de l'espace), puis je le teste
// contre le droit d'écriture sur le dépôt. La valeur n'est jamais réaffichée.
export function CredentialBlock({
  spaceId,
  compact = false,
}: {
  spaceId: string
  /** Dans le bloc du haut de la page Publier : sans cadre, le champ sur une ligne, déjà
   * ouvert quand le jeton manque ou est refusé. */
  compact?: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState('')
  const [messages, setMessages] = useState<string[]>([])
  const key = ['my-credential', spaceId]
  const cred = useQuery({ queryKey: key, queryFn: () => api.myCredential(spaceId) })
  // Le statut du jeton décide si l'on peut publier : à chaque changement, ce qui en
  // dépend est relu (Gael, 08/12/2026 : après la saisie du secret, la page ne se mettait
  // pas à jour et « Publier » restait inactif).
  const update = (data: PersonalCredential) => {
    queryClient.setQueryData(key, data)
    void queryClient.invalidateQueries({ queryKey: ['readiness', spaceId] })
    void queryClient.invalidateQueries({ queryKey: ['publication-state', spaceId] })
  }
  const onError = (err: unknown) => {
    setMessages(errorMessages(t, err))
    // Un test refusé change aussi le statut : on le relit.
    void queryClient.invalidateQueries({ queryKey: key })
  }

  const test = useMutation({
    mutationFn: (id: string) => api.testMyCredential(id, spaceId),
    onSuccess: update,
    onError,
  })
  // Publier exige un jeton éprouvé : il est testé dès qu'il est enregistré, sans
  // attendre un clic sur « Tester ».
  const save = useMutation({
    mutationFn: (id: string) => api.setMyCredential(id, value),
    onSuccess: (data) => {
      update(data)
      setValue('')
      setEditing(false)
      setMessages([])
      test.mutate(data.id)
    },
    onError,
  })

  const data = cred.data
  if (!data) return null
  const asked = compact && (data.status === 'a_saisir' || data.status === 'refuse')
  const title = <p className="panel-label">{t('credentialTitle', { url: data.url })}</p>
  const testButton = (
    <button
      type="button"
      className="btn"
      disabled={data.status === 'a_saisir' || test.isPending}
      onClick={() => {
        setMessages([])
        test.mutate(data.id)
      }}
    >
      {t('credentialTest')}
    </button>
  )
  return (
    <div className={compact ? 'stack stack-tight' : 'panel stack'}>
      {compact ? null : title}
      <ErrorList messages={messages} />
      <div className="row">
        {compact ? title : null}
        <span className={STATUS_CLASS[data.status]}>{t(`credentialStatus_${data.status}`)}</span>
        {data.forge_login ? <span className="muted">{t('credentialLogin', { login: data.forge_login })}</span> : null}
        {data.error_code ? (
          <span className="text-danger">{t(`errors.${data.error_code}`, { defaultValue: data.error_code })}</span>
        ) : null}
      </div>
      {editing || asked ? (
        <form
          className="field-inline"
          onSubmit={(e) => {
            e.preventDefault()
            setMessages([])
            save.mutate(data.id)
          }}
        >
          <input
            className="input"
            type="password"
            autoComplete="off"
            aria-label={t('credentialValue')}
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
          <button type="submit" className="btn btn-primary" disabled={!value.trim() || save.isPending}>
            {t('save')}
          </button>
          {asked && data.status === 'refuse' ? testButton : null}
        </form>
      ) : null}
      {asked ? null : (
        <div className="row">
          <button type="button" className="btn" onClick={() => setEditing((v) => !v)}>
            {t('credentialEnter')}
          </button>
          {testButton}
        </div>
      )}
    </div>
  )
}
