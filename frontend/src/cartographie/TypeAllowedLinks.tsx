import { useTranslation } from 'react-i18next'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../apiClient'
import type { CartoAllowedLinks } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'

// Liens vers les autres objets de l'application (epic 59fd0084, ticket 0318d40d). Gael,
// 14/12/2026 : « dans l'onglet Relations, ajoute un bloc dans lequel on coche les relations
// que l'on veut possibles entre les objets de la carto et les autres objets de
// l'application : une coche pour contrat, une coche pour dataset, une coche pour
// documentation. » Aucune case n'est cochée par défaut (« c'est le paramétrage qui le
// donne ») ; chaque case s'enregistre aussitôt, comme les verrous du type.

export const NO_ALLOWED_LINKS: CartoAllowedLinks = { contrat: false, dataset: false, documentation: false }

const KINDS: { key: keyof CartoAllowedLinks; label: string }[] = [
  { key: 'contrat', label: 'cartoAllowedLinkContract' },
  { key: 'dataset', label: 'cartoAllowedLinkDataset' },
  { key: 'documentation', label: 'cartoAllowedLinkDocumentation' },
]

export function TypeAllowedLinks({
  spaceId,
  branchId,
  slug,
  saved,
  readOnly,
}: {
  spaceId: string
  branchId: string
  slug: string
  saved: CartoAllowedLinks
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (next: CartoAllowedLinks) => api.saveCartoAllowedLinks(spaceId, branchId, slug, next),
    onSuccess: () =>
      Promise.all(
        ['carto-type', 'carto-object', 'carto-object-links', 'draft', 'draftChanges'].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key] }),
        ),
      ),
  })
  // Pendant l'enregistrement, la case montre déjà le choix demandé.
  const shown = save.isPending && save.variables ? save.variables : saved
  return (
    <section className="panel stack carto-type-links" aria-label={t('cartoAllowedLinksTitle')}>
      <div className="carto-detail-title">{t('cartoAllowedLinksTitle')}</div>
      <p className="muted small">{t('cartoAllowedLinksHint')}</p>
      {readOnly
        ? // Sans le droit de modifier : l'état, en texte (pas de case inactive à deviner).
          KINDS.map((kind) => (
            <p key={kind.key}>
              {t(kind.label)} : {t(saved[kind.key] ? 'yes' : 'no')}
            </p>
          ))
        : KINDS.map((kind) => (
            <label key={kind.key} className="row">
              <input
                type="checkbox"
                checked={shown[kind.key]}
                disabled={save.isPending}
                onChange={(e) => save.mutate({ ...shown, [kind.key]: e.target.checked })}
              />
              {t(kind.label)}
            </label>
          ))}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
    </section>
  )
}
