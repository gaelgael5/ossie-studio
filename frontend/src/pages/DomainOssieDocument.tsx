import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, ossieDocumentName } from '../apiClient'
import type { DomainDetail, DomainOssieKind } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { downloadBlob } from '../components/downloadText'
import { errorMessages } from '../errors'

// Document Ossie complet d'un domaine (ticket docflow 02705240, décisions de Gael du
// 5 décembre 2026) : le modèle entier (datasets, relations, métriques) en un seul document
// Ossie 0.1.1 standard, que le serveur assemble à la demande depuis les fichiers du domaine
// et n'écrit jamais. Deux documents possibles, comme les fichiers d'avant le ticket
// 8962ed8d : les datasets consultables (`<domaine>.ossie.yaml`), les virtuels
// (`<domaine>.virtuel.ossie.yaml`). Le choix n'est offert que si les deux existent ; sans
// dataset, pas de document (la norme en demande au moins un) : l'écran le dit.

export function DomainOssieDownload({
  spaceId,
  branchId,
  domain,
  onError,
}: {
  spaceId: string
  branchId: string
  domain: DomainDetail
  /** Les messages d'un refus du serveur, affichés par la page avec ses autres erreurs. */
  onError: (messages: string[]) => void
}) {
  const { t } = useTranslation()
  const kinds: DomainOssieKind[] = []
  if (domain.datasets.some((d) => d.consultable)) kinds.push('consultable')
  if (domain.datasets.some((d) => !d.consultable)) kinds.push('virtual')
  const [chosen, setChosen] = useState<DomainOssieKind | null>(null)
  const kind = chosen && kinds.includes(chosen) ? chosen : kinds[0]
  const download = useMutation({
    mutationFn: (wanted: DomainOssieKind) => api.getDomainOssieDocument(spaceId, branchId, domain.name, wanted),
    onMutate: () => onError([]),
    onSuccess: (blob, wanted) => downloadBlob(ossieDocumentName(domain.name, wanted), blob),
    onError: (err) => onError(errorMessages(t, err)),
  })
  if (!kind) return <span className="muted small">{t('domainOssieNone')}</span>
  // Barre d'outils : le choix garde sa largeur naturelle, à côté du bouton, dans l'en-tête.
  return (
    <span className="toolbar">
      {kinds.length > 1 ? (
        <select
          className="select"
          aria-label={t('domainOssieKind')}
          value={kind}
          onChange={(event) => setChosen(event.target.value as DomainOssieKind)}
        >
          {kinds.map((k) => (
            <option key={k} value={k}>
              {t(`domainOssieKinds.${k}`, { file: ossieDocumentName(domain.name, k) })}
            </option>
          ))}
        </select>
      ) : null}
      <BusyButton
        type="button"
        busy={download.isPending}
        busyText={t('domainOssieDownloading')}
        title={ossieDocumentName(domain.name, kind)}
        onClick={() => download.mutate(kind)}
      >
        {t('domainOssieDownload')}
      </BusyButton>
    </span>
  )
}
