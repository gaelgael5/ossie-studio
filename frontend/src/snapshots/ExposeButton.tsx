import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { SnapshotGenre } from '../apiClient'
import { ExposeDialog, snapshotsKey } from './ExposeDialog'

// Le bouton « Exposer sur un site tiers » de l'écran d'un diagramme (ticket 713ea657). Il
// n'apparaît qu'à qui a le droit « Diagrammes : exposer » sur l'espace (le serveur le dit :
// `can_expose`, et refuse la création sans lui). Un document sans version publiée ne s'expose
// pas encore : le cliché montre la version publiée, le bouton dit pourquoi il est inactif.

export function ExposeButton({
  spaceId,
  branchId,
  genre,
  docKey,
  name,
  currentView,
}: {
  spaceId: string
  branchId: string
  genre: SnapshotGenre
  docKey: string
  name: string
  /** La vue affichée dans l'éditeur, lue à l'ouverture du cadre. */
  currentView?: () => string | undefined
}) {
  const { t } = useTranslation()
  const [opened, setOpened] = useState<{ view?: string } | null>(null)
  const list = useQuery({
    queryKey: snapshotsKey(spaceId, branchId, genre, docKey),
    queryFn: () => api.listSnapshots(spaceId, branchId, genre, docKey),
  })
  if (!list.data?.can_expose) return null
  const unpublished = !list.data.published
  return (
    <>
      <button
        type="button"
        className="btn"
        disabled={unpublished}
        title={unpublished ? t('snapshotUnpublished') : undefined}
        onClick={() => setOpened({ view: currentView?.() })}
      >
        {t('snapshotExpose')}
      </button>
      {opened ? (
        <ExposeDialog
          spaceId={spaceId}
          branchId={branchId}
          genre={genre}
          docKey={docKey}
          name={name}
          list={list.data}
          initialView={opened.view}
          onClose={() => setOpened(null)}
        />
      ) : null}
    </>
  )
}
