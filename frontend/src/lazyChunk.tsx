import { lazy, type ComponentType, type LazyExoticComponent } from 'react'
import { useTranslation } from 'react-i18next'

// Un morceau de code chargé à la demande (éditeur Markdown, JSLT, Monaco…) peut ne
// plus exister : un onglet ouvert avant un redéploiement réclame l'ancien nom haché
// (bug 77d48dad). Le rechargement automatique (main.tsx, bug f5f5bfa9) n'a pas lieu
// quand l'écran a des modifications non enregistrées ; sans ce garde-fou, `lazy` lit
// `.default` d'un module absent et tout l'écran plante, saisie comprise. Ici, seul
// l'éditeur est remplacé par un message : la saisie reste et peut être enregistrée.

/** Ce qui remplace un éditeur introuvable. */
export function ChunkMissing() {
  const { t } = useTranslation()
  return (
    <div className="notice stack" role="alert">
      <span>{t('chunkMissing')}</span>
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={() => window.location.reload()}>
          {t('chunkReload')}
        </button>
      </div>
    </div>
  )
}

/** Comme `lazy`, mais un import en échec (ou rendu vide, quand le rechargement
 * automatique a avalé l'erreur) donne `ChunkMissing` au lieu d'une exception. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- même contrainte que `lazy`
export function lazyChunk<T extends ComponentType<any>>(
  load: () => Promise<{ default: T } | undefined>,
): LazyExoticComponent<T> {
  const missing = { default: ChunkMissing as unknown as T }
  return lazy(() =>
    load().then(
      (module) => (module?.default ? module : missing),
      () => missing,
    ),
  )
}
