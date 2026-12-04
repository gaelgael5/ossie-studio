import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { ApiRequestError } from '../errors'
import { BusyButton } from '../components/BusyButton'

// Les éléments d'un modèle disparus de la cartographie (ticket c152f66b). Un import peut
// supprimer un objet qu'un modèle cite encore : avant, le modèle ne s'ouvrait plus
// (« modèle incohérent ») ou, ouvert avant l'import, était refusé à l'enregistrement par
// un code. Le serveur les nomme désormais (`disparus`, à l'ouverture comme dans le refus
// d'enregistrement) et transmet au composant un document de remplacement pour chacun ;
// la page les signale ici et propose de les retirer.
//
// Le composant urban-archimate n'a pas de marque propre à un élément (couleur, style) :
// un disparu se repère sur le dessin à son nom, « ⚠ Disparu : CLÉ ». Le retrait est un
// geste de la personne (jamais de remplacement automatique par un autre objet : rien ne
// prouve que MPR-0001-1 est l'ancien MPR-0001).

export interface VanishedItem {
  cle: string
  type: string | null
  relation: boolean
  /** « absent » : l'objet n'existe plus ; « extremite » : une extrémité de la relation. */
  cause: string
  /** Faux : une relation qu'aucune vue ne dessine, seulement nommée ici. */
  dessine?: boolean
}

function asItems(value: unknown): VanishedItem[] {
  return Array.isArray(value) ? (value as VanishedItem[]) : []
}

/** Les disparus d'un modèle hydraté. */
export function vanishedOf(hydrated: Record<string, unknown> | undefined): VanishedItem[] {
  return asItems(hydrated?.disparus)
}

/** Les disparus nommés par un refus d'enregistrement (objet supprimé modèle ouvert). */
export function vanishedOfError(error: unknown): VanishedItem[] {
  return error instanceof ApiRequestError ? asItems(error.body.error_args?.disparus) : []
}

/** Le modèle tel que le reçoit le composant : sans `disparus` (son contrat le refuse),
 * chaque remplacement nommé « ⚠ Disparu : CLÉ » pour se repérer sur le dessin. */
export function forEditor(hydrated: Record<string, unknown>, t: TFunction): Record<string, unknown> {
  const items = vanishedOf(hydrated)
  if (items.length === 0) return hydrated
  const keys = new Set(items.map((v) => v.cle))
  const rest = { ...hydrated }
  delete rest.disparus
  type Doc = { chemin?: string; data: { cle?: string; [k: string]: unknown } }
  const documents = ((rest.documents ?? []) as Doc[]).map((d) =>
    d.data.cle && keys.has(d.data.cle) ? { ...d, data: { ...d.data, nom: t('cartoVanishedName', { key: d.data.cle }) } } : d,
  )
  return { ...rest, documents }
}

export function VanishedBanner({
  items,
  canWrite,
  busy,
  onRemove,
}: {
  items: VanishedItem[]
  canWrite: boolean
  busy: boolean
  onRemove: () => void
}) {
  const { t } = useTranslation()
  if (items.length === 0) return null
  return (
    <div className="carto-model-warn stack" role="alert" aria-label={t('cartoVanishedLabel')}>
      <strong>{t('cartoVanishedTitle', { count: items.length })}</strong>
      <ul className="small">
        {items.map((v) => (
          <li key={v.cle}>
            <span className="mono">{v.type ? `${v.type}/${v.cle}` : v.cle}</span>
            {' — '}
            {v.relation ? t('cartoVanishedRelation') : t('cartoVanishedElement')}
            {v.cause === 'extremite' ? ` · ${t('cartoVanishedEnd')}` : ''}
            {v.dessine === false ? ` · ${t('cartoVanishedNotDrawn')}` : ''}
          </li>
        ))}
      </ul>
      <span className="small">{t(canWrite ? 'cartoVanishedHint' : 'cartoVanishedReadOnly')}</span>
      {canWrite ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-sm btn-primary"
            busy={busy}
            busyText={t('cartoModelSaveBusy')}
            onClick={onRemove}
          >
            {t('cartoVanishedRemove')}
          </BusyButton>
        </div>
      ) : null}
    </div>
  )
}
