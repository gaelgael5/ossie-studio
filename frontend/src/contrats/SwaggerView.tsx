import SwaggerUI, { type SwaggerRequest } from 'swagger-ui-react'
import 'swagger-ui-react/swagger-ui.css'

/** Swagger UI n'envoie aucune requête depuis cette vue. Deux raisons :
 * - « Try it out » enverrait l'appel aux `servers` du contrat ; un contrat sans `servers`, ou
 *   avec une adresse relative, viserait Ossie lui-même avec le cookie de session de la
 *   personne qui lit : un contrat déposé ferait agir son lecteur sur Ossie. D'où aussi
 *   `supportedSubmitMethods={[]}` ;
 * - un `$ref` vers une autre adresse serait lu par le navigateur du lecteur, ce qui révèle sa
 *   visite au site visé. La version déposée est un fichier seul : un `$ref` externe reste
 *   affiché comme non résolu, comme dans la lecture facile.
 * Une image dans une description (`![](https://…)`) reste affichée, comme dans la lecture
 * facile (BlockNote) : ce n'est pas une requête de Swagger UI. */
export function refuseRequest(request: SwaggerRequest): never {
  throw new Error(`Swagger : requête refusée (${request.url})`)
}

/** Sans « Try it out », « Authorize » et les cadenas des opérations ne servent à rien : ils
 * feraient saisir une clé ou ouvrir la connexion OAuth du contrat pour rien. Retirés. */
const READ_ONLY_PLUGIN = {
  components: { authorizeBtn: () => null, authorizeOperationBtn: () => null },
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
