import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ConnectionOwner } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from './ErrorList'

// Connexions par personne (Gael, 08/12/2026 : « quand [un collègue] se connecte il voit mes
// secrets et mes connexions »). Une connexion est à qui la crée, ou à l'application. Elle ne
// se partage pas (ticket d6c0e8f2) : ce qui se partage, ce sont les connexions d'un espace.
// Ticket 88bc0595 : une connexion personnelle est déclarée dans un espace ; celle d'avant,
// qui n'en a pas, se rattache une fois à l'un des espaces de son propriétaire.

interface Owned {
  owner?: ConnectionOwner
  owner_label?: string
  space_name?: string
  needs_space?: boolean
}

export function OwnerBadge({ connection }: { connection: Owned }) {
  const { t } = useTranslation()
  if (!connection.owner) return null
  return (
    <>
      <span className={`badge connection-owner connection-owner-${connection.owner}`}>
        {connection.owner === 'person'
          ? connection.owner_label
          : t(`connectionOwner_${connection.owner}`)}
      </span>
      {connection.space_name ? (
        <span className="badge connection-space"> {connection.space_name}</span>
      ) : null}
      {connection.needs_space ? (
        <span className="badge badge-warn connection-space"> {t('connectionNeedsSpace')}</span>
      ) : null}
    </>
  )
}

/** Le choix de l'espace où déclarer une nouvelle connexion personnelle : ceux où la
 * personne peut déclarer des sources. Sans aucun, elle ne peut pas en créer. */
export function ConnectionSpaceField({
  id,
  value,
  onChange,
}: {
  id: string
  value: string
  onChange: (spaceId: string) => void
}) {
  const { t } = useTranslation()
  const spaces = useQuery({ queryKey: ['connections', 'spaces'], queryFn: api.listConnectionSpaces })
  const choices = spaces.data?.spaces ?? []
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {t('connectionSpaceLabel')}
      </label>
      <select id={id} className="select" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">
          {spaces.isSuccess && choices.length === 0 ? t('connectionNoSpace') : t('connectionChooseSpace')}
        </option>
        {choices.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </select>
    </div>
  )
}

/** Rattacher à un espace une connexion personnelle d'avant, qui n'en a pas. */
export function AttachSpace({
  kind,
  connectionId,
  invalidate,
}: {
  kind: 'forge' | 'database'
  connectionId: string
  invalidate: () => Promise<void>
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [spaceId, setSpaceId] = useState('')
  const spaces = useQuery({
    queryKey: ['connections', kind, connectionId, 'spaces'],
    queryFn: () => api.listAttachableSpaces(kind, connectionId),
    enabled: open,
  })
  const attach = useMutation({
    mutationFn: () => api.attachConnectionSpace(kind, connectionId, spaceId),
    onSuccess: async () => {
      setOpen(false)
      await invalidate()
    },
  })
  if (!open) {
    return (
      <button
        type="button"
        className="btn btn-sm"
        onClick={(e) => {
          e.stopPropagation()
          setOpen(true)
        }}
      >
        {t('connectionAttach')}
      </button>
    )
  }
  const choices = spaces.data?.spaces ?? []
  const select = `attach-${connectionId}`
  return (
    <form
      className="field-inline"
      onClick={(e) => e.stopPropagation()}
      onSubmit={(e) => {
        e.preventDefault()
        attach.mutate()
      }}
    >
      <label className="sr-only" htmlFor={select}>
        {t('connectionSpaceLabel')}
      </label>
      <select id={select} className="select" value={spaceId} onChange={(e) => setSpaceId(e.target.value)}>
        <option value="">
          {spaces.isSuccess && choices.length === 0 ? t('connectionNoSpace') : t('connectionChooseSpace')}
        </option>
        {choices.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </select>
      <button type="submit" className="btn btn-sm btn-primary" disabled={!spaceId || attach.isPending}>
        {t('connectionAttachConfirm')}
      </button>
      <button type="button" className="btn btn-sm" onClick={() => setOpen(false)}>
        {t('cancel')}
      </button>
      <ErrorList messages={attach.error ? errorMessages(t, attach.error) : []} />
    </form>
  )
}
