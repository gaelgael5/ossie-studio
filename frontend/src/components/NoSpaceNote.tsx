import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessages } from '../errors'
import { useGlobalCan } from '../hooks'
import { useWorkspace } from '../workspace'
import { ErrorList } from './ErrorList'

/** `/spaces?nouveau=1` ouvre la page Espaces avec son formulaire de création déjà déplié. */
export const NEW_SPACE_PARAM = 'nouveau'

/** Ce qu'on dit à une personne qui n'a aucun espace : les mêmes mots sur les écrans et dans
 * l'infobulle de la barre. Créer demande `spaces:create` ; `spaces:read` aussi, sans quoi la
 * page Espaces renvoie à l'accueil et le bouton ne mènerait nulle part. */
export function useNoSpace(): { canCreate: boolean; text: string } {
  const { t } = useTranslation()
  const can = useGlobalCan()
  const canCreate = can('spaces:create') && can('spaces:read')
  return { canCreate, text: t(canCreate ? 'noSpaceIntro' : 'welcomeNoSpace') }
}

// Message « aucun espace » avec le chemin pour en sortir, commun à tous les écrans d'un
// espace. « Espaces » n'est plus dans le menu principal : dire d'y aller ne suffisait pas.
// Il attend que la liste soit lue : pendant le chargement, ou si elle ne se lit pas, dire
// « aucun espace » serait faux.
export function NoSpaceNote() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  const { canCreate, text } = useNoSpace()
  if (ws.spacesError) return <ErrorList messages={errorMessages(t, ws.spacesError)} />
  if (ws.knownSpaceId !== null) return <p className="muted">{t('loading')}</p>
  return (
    <div className="empty-note stack">
      <span>{text}</span>
      {canCreate ? (
        <div className="row">
          <Link to={`/spaces?${NEW_SPACE_PARAM}=1`} className="btn btn-primary">
            {t('createFirstSpace')}
          </Link>
        </div>
      ) : null}
    </div>
  )
}
