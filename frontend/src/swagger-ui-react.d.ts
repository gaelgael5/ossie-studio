// swagger-ui-react ne publie pas ses types, et @types/swagger-ui-react a plusieurs versions
// de retard (5.18 pour 5.36) : seules les props dont Ossie se sert sont déclarées ici.
declare module 'swagger-ui-react' {
  import type { ComponentType } from 'react'

  export interface SwaggerRequest {
    url: string
    [key: string]: unknown
  }

  export interface SwaggerUIProps {
    spec?: string | object
    docExpansion?: 'list' | 'full' | 'none'
    supportedSubmitMethods?: string[]
    requestInterceptor?: (request: SwaggerRequest) => SwaggerRequest | Promise<SwaggerRequest>
    plugins?: object[]
  }

  const SwaggerUI: ComponentType<SwaggerUIProps>
  export default SwaggerUI
}

declare module 'swagger-ui-react/swagger-ui.css'
