import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { SnapshotGenre, SnapshotItem } from '../apiClient'
import { ExposeDialog, snapshotsKey } from './ExposeDialog'
import { SnapshotListDialog } from './SnapshotListDialog'

// Le bouton « Exposer sur un site tiers » de l'écran d'un diagramme (ticket 713ea657). Il
// n'apparaît qu'à qui a le droit « Diagrammes : exposer » sur l'espace, et pour un diagramme
// de datasets celui de modifier les domaines (ticket d3278ec4) : le serveur le dit
// (`can_expose`) et refuse la création, le recadrage et la suppression sans lui. Un document sans version publiée ne s'expose
// pas encore : le cliché montre la version publiée, le bouton dit pourquoi il est inactif.
//
// À côté, « Clichés exposés (N) » ouvre la liste des clichés du document (ticket 9ad67d49) :
// pour qui peut exposer, toujours (une liste vide dit qu'il n'y en a pas) ; pour qui lit
// seulement, dès qu'il y a un cliché, en lecture seule avec « Copier le lien ». Recadrer
// depuis la liste rouvre le cadre sur les paramètres du cliché, puis revient à la liste.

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
  const [opened, setOpened] = useState<{ view?: string; existing?: SnapshotItem } | null>(null)
  const [listing, setListing] = useState(false)
  const list = useQuery({
    queryKey: snapshotsKey(spaceId, branchId, genre, docKey),
    queryFn: () => api.listSnapshots(spaceId, branchId, genre, docKey),
  })
  const data = list.data
  if (!data) return null
  // Une réponse inattendue ne casse pas l'écran du diagramme : pas de liste, pas de bouton.
  const count = Array.isArray(data.items) ? data.items.length : 0
  if (!data.can_expose && count === 0) return null
  const unpublished = !data.published
  return (
    <>
      {data.can_expose ? (
        <button
          type="button"
          className="btn"
          disabled={unpublished}
          title={unpublished ? t('snapshotUnpublished') : undefined}
          onClick={() => setOpened({ view: currentView?.() })}
        >
          {t('snapshotExpose')}
        </button>
      ) : null}
      <button type="button" className="btn" onClick={() => setListing(true)}>
        {t('snapshotListOpen', { count })}
      </button>
      {listing && !opened ? (
        <SnapshotListDialog
          spaceId={spaceId}
          branchId={branchId}
          genre={genre}
          docKey={docKey}
          name={name}
          list={data}
          onReframe={(item) => setOpened({ existing: item })}
          onClose={() => setListing(false)}
        />
      ) : null}
      {opened ? (
        <ExposeDialog
          spaceId={spaceId}
          branchId={branchId}
          genre={genre}
          docKey={docKey}
          name={name}
          list={data}
          initialView={opened.view}
          existing={opened.existing}
          onClose={() => setOpened(null)}
        />
      ) : null}
    </>
  )
}
