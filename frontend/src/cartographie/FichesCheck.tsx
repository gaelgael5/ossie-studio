import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoFichesCheck } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { errorMessages } from '../errors'

// Contrôle des fiches des producteurs de contenu et « Tout régénérer » (epic bc81f597,
// ticket 79eb7c44), dans l'onglet « Producteurs de contenu » d'un type (`typeSlug` : ses
// gabarits) et dans la fiche de l'espace (tous les types).
//
// Le contrôle se lance à la demande : le serveur recalcule les fiches sur la branche
// publiée et les compare aux fichiers présents, sans rien écrire ; le résultat s'affiche
// ici, par gabarit. « Tout régénérer » corrige ce qui diffère dans le brouillon de la
// personne, qui le publie comme n'importe quel changement ; il demande le droit de modifier
// la cartographie (le serveur le refuse aussi).

const COLUMNS = ['a_jour', 'differentes', 'manquantes', 'en_trop'] as const

function regeneratedText(t: TFunction, written: number, removed: number): string {
  const parts = [
    written ? t('publishFichesWritten', { count: written }) : null,
    removed ? t('publishFichesRemoved', { count: removed }) : null,
  ].filter((part): part is string => part !== null)
  return parts.length > 0 ? t('cartoFichesRegenerated', { parts: parts.join(', ') }) : t('cartoFichesRegeneratedNone')
}

export function FichesCheck({
  spaceId,
  branchId,
  typeSlug,
  readOnly,
}: {
  spaceId: string
  branchId: string
  typeSlug?: string
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const check = useMutation({ mutationFn: () => api.checkCartoFiches(spaceId, branchId, typeSlug) })
  const regenerate = useMutation({
    mutationFn: () => api.regenerateCartoFiches(spaceId, branchId, typeSlug),
    // Le brouillon a changé : ce qui le montre se relit.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['draft', spaceId, branchId] }),
  })
  // Les types ignorés se disent par leur titre : la liste des types ne se lit que si le serveur
  // en signale (absent ou vide, ancien serveur compris : rien ne s'affiche, rien ne se lit).
  const skipped = regenerate.data?.types_refuses ?? []
  const types = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
    enabled: skipped.length > 0,
  })
  const titles = new Map((types.data?.types ?? []).map((type) => [type.slug, type.title]))
  const error = check.error ?? regenerate.error
  return (
    <section className="stack stack-tight carto-fiches-check" aria-labelledby="carto-fiches-check-title">
      <h3 id="carto-fiches-check-title" className="section-title">
        {t('cartoFichesCheckTitle')}
      </h3>
      <p className="muted small">{t(typeSlug ? 'cartoFichesCheckHintType' : 'cartoFichesCheckHintSpace')}</p>
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-sm"
          busy={check.isPending}
          busyText={t('cartoFichesCheckBusy')}
          onClick={() => check.mutate()}
        >
          {t('cartoFichesCheck')}
        </BusyButton>
        {!readOnly ? (
          <BusyButton
            type="button"
            className="btn btn-sm"
            busy={regenerate.isPending}
            busyText={t('cartoFichesRegenerateBusy')}
            onClick={() => regenerate.mutate()}
          >
            {t('cartoFichesRegenerate')}
          </BusyButton>
        ) : null}
      </div>
      {readOnly ? <p className="muted small">{t('cartoFichesRegenerateReadOnly')}</p> : null}
      <ErrorList messages={error ? errorMessages(t, error) : []} />
      {regenerate.data ? (
        <p role="status">
          {regeneratedText(t, regenerate.data.ecrites.length, regenerate.data.supprimees.length)}
        </p>
      ) : null}
      {skipped.length > 0 ? (
        <p className="text-warn" role="status">
          {t('cartoFichesRegeneratedSkipped', { types: skipped.map((slug) => titles.get(slug) ?? slug).join(', ') })}
        </p>
      ) : null}
      {check.data ? <CheckResult result={check.data} withType={!typeSlug} /> : null}
    </section>
  )
}

function CheckResult({ result, withType }: { result: CartoFichesCheck; withType: boolean }) {
  const { t } = useTranslation()
  if (result.gabarits.length === 0) return <p>{t('cartoFichesCheckNone')}</p>
  const wrong = result.total.differentes + result.total.manquantes + result.total.en_trop
  return (
    <div className="stack stack-tight">
      <p role="status">
        {wrong > 0 ? t('cartoFichesCheckWrong', { count: wrong }) : t('cartoFichesCheckOk', { count: result.total.a_jour })}
      </p>
      <div className="table-wrap">
        <table className="table" aria-label={t('cartoFichesCheckTable')}>
          <thead>
            <tr>
              {withType ? <th scope="col">{t('cartoFichesCheckType')}</th> : null}
              <th scope="col">{t('cartoFichesCheckGabarit')}</th>
              {COLUMNS.map((column) => (
                <th key={column} scope="col" className="num">
                  {t(`cartoFichesCheck_${column}`)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.gabarits.map((row) => (
              <tr key={`${row.type}/${row.gabarit}`}>
                {withType ? <td>{row.type}</td> : null}
                <td>{row.gabarit}</td>
                {COLUMNS.map((column) => (
                  <td key={column} className={`num${column !== 'a_jour' && row[column] > 0 ? ' text-warn' : ''}`}>
                    {row[column]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
