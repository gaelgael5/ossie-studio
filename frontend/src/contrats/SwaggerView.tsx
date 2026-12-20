import SwaggerUI, { type SwaggerRequest } from 'swagger-ui-react'
import 'swagger-ui-react/swagger-ui.css'
import { type ComponentType, useMemo } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { replaceRemoteMedia } from '../components/remoteMedia'

/** Swagger UI n'envoie aucune requête depuis cette vue. Deux raisons :
 * - « Try it out » enverrait l'appel aux `servers` du contrat ; un contrat sans `servers`, ou
 *   avec une adresse relative, viserait Ossie lui-même avec le cookie de session de la
 *   personne qui lit : un contrat déposé ferait agir son lecteur sur Ossie. D'où aussi
 *   `supportedSubmitMethods={[]}` ;
 * - un `$ref` vers une autre adresse serait lu par le navigateur du lecteur, ce qui révèle sa
 *   visite au site visé. La version déposée est un fichier seul : un `$ref` externe reste
 *   affiché comme non résolu, comme dans la lecture facile.
 * Une image distante d'une description n'est pas chargée non plus : voir plus bas. */
export function refuseRequest(request: SwaggerRequest): never {
  throw new Error(`Swagger : requête refusée (${request.url})`)
}

/** Le Markdown d'une description, sans média distant (ticket 06cf8e16) : une image ou une
 * vidéo d'un autre hôte (`![](https://…)`) ferait appeler cet hôte par le navigateur de
 * chaque lecteur. Swagger UI rend et nettoie le Markdown lui-même (avec sa propre instance
 * de DOMPurify, hors d'atteinte) : son rendu est produit en texte, relu dans un document
 * inerte où rien ne se charge, et chaque média distant y devient un lien vers son adresse. */
function withoutRemoteMarkdown(Original: ComponentType<Record<string, unknown>>) {
  return function GuardedMarkdown(props: Record<string, unknown>) {
    const html = renderToStaticMarkup(<Original {...props} />)
    const shown = useMemo(() => {
      if (!html) return null
      const body = new DOMParser().parseFromString(html, 'text/html').body
      replaceRemoteMedia(body)
      const root = body.childNodes.length === 1 ? body.firstElementChild : null
      return root ? { className: root.className, html: root.innerHTML } : { className: '', html: body.innerHTML }
    }, [html])
    if (shown === null) return null
    return <div className={shown.className} dangerouslySetInnerHTML={{ __html: shown.html }} />
  }
}

/** Sans « Try it out », « Authorize » et les cadenas des opérations ne servent à rien : ils
 * feraient saisir une clé ou ouvrir la connexion OAuth du contrat pour rien. Retirés. */
const READ_ONLY_PLUGIN = {
  components: { authorizeBtn: () => null, authorizeOperationBtn: () => null },
  wrapComponents: { Markdown: withoutRemoteMarkdown },
}

/** La vue Swagger UI standard d'un contrat OpenAPI (ou Swagger 2.0), en lecture seule.
 * Chargée à la demande (`lazyChunk`) : la bibliothèque pèse plus que le reste de la fiche. */
export default function SwaggerView({ spec }: { spec: string }) {
  return (
    // Swagger UI n'a qu'un thème clair : son cadre garde un fond blanc sous tous les thèmes d'Ossie.
    <div className="swagger-frame">
      <SwaggerUI
        spec={spec}
        docExpansion="list"
        supportedSubmitMethods={[]}
        requestInterceptor={refuseRequest}
        plugins={[READ_ONLY_PLUGIN]}
      />
    </div>
  )
}
