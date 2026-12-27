import { useCallback, useState } from 'react'
import { useLocation, useSearchParams } from 'react-router'

// Le document ou la version ouverts sur la fiche d'un contrat (ticket G6) : l'adresse les
// demande (`?document=`, `?version=`), un clic dans la page les change. Chaque navigation,
// même vers la même adresse ou par « précédent », rend la main à l'adresse ; entre deux
// navigations, le choix fait dans la page tient, relectures comprises. La fiche n'est pas
// remontée pour autant : ses fenêtres et ses dépôts en cours restent ouverts.

/** La valeur du paramètre `param`, et de quoi la changer depuis la page. */
export function useAddressChoice(param: string): [string | null, (value: string | null) => void] {
  const location = useLocation()
  const [searchParams] = useSearchParams()
  // Le choix fait dans la page vaut pour la navigation où il a été fait (sa clé d'historique).
  const [choice, setChoice] = useState<{ navigation: string; value: string | null } | null>(null)
  const choose = useCallback(
    (value: string | null) => setChoice({ navigation: location.key, value }),
    [location.key],
  )
  const value = choice?.navigation === location.key ? choice.value : searchParams.get(param)
  return [value, choose]
}
