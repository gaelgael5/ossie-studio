FROM node:22-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
# Dépendance locale (`file:vendor/…tgz`, éditeur de schéma des référentiels) :
# présente avant `npm ci`, qui l'installe — sans elle le build échoue (ENOENT).
COPY vendor ./vendor
RUN npm ci
COPY . .
# Page « Licences » (ticket d66ecb98) : la licence de chaque paquet npm distribué (hors
# devDependencies), lue dans node_modules ; servie à côté du bundle. Une licence
# introuvable est écrite dans le journal du build, sans le faire échouer.
RUN node scripts/licences.mjs public/licences-interface.json
# Monaco (ticket a29fd1ec) s'ajoute à BlockNote et Mermaid : le tas par défaut
# de Node ne suffit plus au build (« heap out of memory » constaté).
ENV NODE_OPTIONS=--max-old-space-size=4096
RUN npm run build

# Branche stable maintenue de nginx (1.27 n'a plus de correctifs).
FROM nginx:1.30-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
