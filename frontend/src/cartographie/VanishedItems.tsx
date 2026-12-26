import { useTranslation } from 'react-i18next'
import i18next from 'i18next'
import type { TFunction } from 'i18next'
import { ApiRequestError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import type { ArchimateElement } from './urbanArchimate'
import { applyRelationStyles } from './relationStyles'
import type { RelationStyles } from './relationStyles'

// Les éléments d'un modèle disparus de la cartographie (ticket c152f66b). Un import peut
// supprimer un objet qu'un modèle cite encore : avant, le modèle ne s'ouvrait plus
// (« modèle incohérent ») ou, ouvert avant l'import, était refusé à l'enregistrement par
// un code. Le serveur les nomme désormais (`disparus`, à l'ouverture comme dans le refus
// d'enregistrement) et transmet au composant un document de remplacement pour chacun ;
// la page les signale ici et propose de les retirer.
//
// Un disparu se repère sur le dessin à son nom, « ⚠ Disparu : CLÉ », dessiné en rouge par la
// marque « en erreur » du composant (urban-archimate 0.15.0, ticket 838c15e1 : Gael trouvait
// que l'étiquette se perdait parmi les autres ; le rouge s'ajoute au nom). Le retrait est un
// geste de la personne (jamais de remplacement automatique par un autre objet : rien ne
// prouve que VNT-0007-1 est l'ancien VNT-0007).
//
// Relation aux bouts changés (cause « bouts », ticket 976a3dc3) : un import forcé a changé
// sa source ou sa cible sans toucher au modèle. Elle existe toujours ; son trait garde les
// anciens nœuds et se repère à son nom, « ⚠ Incohérent : CLÉ ». Le bandeau la nomme à part,
// avec ses bouts actuels : « disparu » serait faux.

export interface VanishedItem {
  cle: string
  type: string | null
  relation: boolean
  /** « absent » : l'objet n'existe plus ; « extremite » : une extrémité de la relation ;
   * « bouts » : la relation existe, ses bouts ne sont plus ceux du trait (ticket 976a3dc3). */
  cause: string
  /** Cause « bouts » : la source et la cible actuelles (`type/CLÉ`). */
  source?: string
  cible?: string
  /** Faux : une relation qu'aucune vue ne dessine, seulement nommée ici. */
  dessine?: boolean
}

function asItems(value: unknown): VanishedItem[] {
  return Array.isArray(value) ? (value as VanishedItem[]) : []
}

/** Une relation qui existe toujours, mais dont le trait relie d'anciens bouts. */
export function isMoved(item: VanishedItem): boolean {
  return item.cause === MOVED
}

const MOVED = 'bouts'

/** Les disparus d'un modèle hydraté. */
export function vanishedOf(hydrated: Record<string, unknown> | undefined): VanishedItem[] {
  return asItems(hydrated?.disparus)
}

/** Les clés des disparus et des relations incohérentes, que le composant dessine en rouge
 * (`setObjectsInError`, ticket 838c15e1). */
export function vanishedKeys(hydrated: Record<string, unknown> | undefined): string[] {
  return vanishedOf(hydrated).map((v) => v.cle)
}

/** Les disparus nommés par un refus d'enregistrement (objet supprimé modèle ouvert). */
export function vanishedOfError(error: unknown): VanishedItem[] {
  return error instanceof ApiRequestError ? asItems(error.body.error_args?.disparus) : []
}

/** Le modèle sans la liste `disparus`, que le contrat du composant refuse (racine fermée).
 * Les remplacements des disparus restent dans `documents`, nommés par leur clé : c'est ce
 * que dessine le cliché d'une vue exposée (décision de Gael : pas de marque pour les
 * lecteurs extérieurs). */
export function withoutVanished(hydrated: Record<string, unknown>): Record<string, unknown> {
  if (!('disparus' in hydrated)) return hydrated
  const rest = { ...hydrated }
  delete rest.disparus
  return rest
}

/** Le modèle tel que le reçoit le composant : sans `disparus` (son contrat le refuse),
 * chaque remplacement nommé « ⚠ Disparu : CLÉ » pour se repérer sur le dessin. */
export function forEditor(hydrated: Record<string, unknown>, t: TFunction): Record<string, unknown> {
  const items = vanishedOf(hydrated)
  if (items.length === 0) return withoutVanished(hydrated)
  const names = new Map(items.map((v) => [v.cle, isMoved(v) ? 'cartoMovedName' : 'cartoVanishedName']))
  const rest = withoutVanished(hydrated)
  type Doc = { chemin?: string; data: { cle?: string; [k: string]: unknown } }
  const documents = ((rest.documents ?? []) as Doc[]).map((d) => {
    const name = d.data.cle ? names.get(d.data.cle) : undefined
    return name ? { ...d, data: { ...d.data, nom: t(name, { key: d.data.cle }) } } : d
  })
  return { ...rest, documents }
}

/** Charge un modèle dans le composant d'un export d'image (SVG, PNG), comme l'éditeur le
 * dessine : disparus nommés « ⚠ … » et en rouge. Gael, 15/12/2026 : un disparu doit se voir
 * dans l'export. Les clichés des vues exposées ne passent pas par ici (décision de Gael :
 * pas de marque pour les lecteurs extérieurs).
 * Le style du trait des relations par type (ticket 1b3f33e3) est donné aussi : un export
 * d'image montre le trait que l'éditeur dessine. Obligatoire ici, pour qu'aucun export ne
 * l'oublie ; `{}` : la notation. */
export async function loadForImageExport(
  element: ArchimateElement,
  hydrated: Record<string, unknown>,
  styles: RelationStyles,
  t: TFunction = i18next.t.bind(i18next),
): Promise<void> {
  applyRelationStyles(element, styles)
  const keys = vanishedKeys(hydrated)
  // Avant le chargement : le composant l'accepte, et le premier dessin est déjà le bon.
  if (keys.length > 0) element.setObjectsInError?.(keys)
  await element.loadModel(forEditor(hydrated, t))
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
  const gone = items.filter((v) => !isMoved(v))
  const moved = items.filter(isMoved)
  return (
    <div className="carto-model-warn stack" role="alert" aria-label={t(gone.length > 0 ? 'cartoVanishedLabel' : 'cartoMovedLabel')}>
      {gone.length > 0 ? <VanishedList items={gone} canWrite={canWrite} /> : null}
      {moved.length > 0 ? <MovedList items={moved} canWrite={canWrite} /> : null}
      {canWrite ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-sm btn-primary"
            busy={busy}
            busyText={t('cartoModelSaveBusy')}
            onClick={onRemove}
          >
            {/* Une relation aux bouts changés existe toujours : le geste la retire du modèle,
                pas de la cartographie, et « disparus » serait faux. */}
            {t(moved.length > 0 ? 'cartoMovedRemove' : 'cartoVanishedRemove')}
          </BusyButton>
        </div>
      ) : null}
    </div>
  )
}

function VanishedList({ items, canWrite }: { items: VanishedItem[]; canWrite: boolean }) {
  const { t } = useTranslation()
  return (
    <>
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
    </>
  )
}

/** Les relations aux bouts changés (ticket 976a3dc3), avec leurs bouts actuels. */
function MovedList({ items, canWrite }: { items: VanishedItem[]; canWrite: boolean }) {
  const { t } = useTranslation()
  return (
    <>
      <strong>{t('cartoMovedTitle', { count: items.length })}</strong>
      <ul className="small" aria-label={t('cartoMovedLabel')}>
        {items.map((v) => (
          <li key={v.cle}>
            <span className="mono">{v.type ? `${v.type}/${v.cle}` : v.cle}</span>
            {v.source && v.cible ? ` — ${t('cartoMovedNow', { source: v.source, cible: v.cible })}` : ''}
            {v.dessine === false ? ` · ${t('cartoVanishedNotDrawn')}` : ''}
          </li>
        ))}
      </ul>
      <span className="small">{t(canWrite ? 'cartoMovedHint' : 'cartoMovedReadOnly')}</span>
    </>
  )
}
