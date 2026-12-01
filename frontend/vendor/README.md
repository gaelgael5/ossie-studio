# Paquets vendus

## jsonjoy-builder-1.0.4-89529b6.tgz

Éditeur visuel de JSON Schema, licence MIT. Repris **tel quel** de l'application Miles
(`portail/frontend/vendor/jsonjoy-builder-1.0.4-89529b6.tgz`, même fichier, même
empreinte SHA-256 `869e3131…76a6`), avec son éditeur de modèle (`SchemaEditor`), pour
l'onglet Modèle des référentiels (ticket docflow 829a86a7 : « reprendre ce qu'on a
fait pour Miles »).

- **Pourquoi pas npm** (comme Miles) : la version publiée (1.0.4, 25/06/2026) ne gère
  pas les `$ref` ; le support a été fusionné sur GitHub le 02/09/2026 sans nouvelle
  version publiée.
- **Provenance** : https://github.com/lovasoa/jsonjoy-builder, commit
  `89529b6f1d69a77861137c9e2c931af79c26b0d3` (2 septembre 2026).
- **React 19** : la bibliothèque rend ses contextes directement (`<Context value>`),
  écriture de React 19. Le frontend est en React 19 depuis le ticket docflow
  c3e24590 ; la copie corrigée pour React 18 qui vivait ici a été supprimée.
  Vérifié par `src/referentiels/jsonjoy.test.tsx`.
- **À faire** : repasser sur la version npm dès qu'une version ≥ 1.0.5 publie le
  support des `$ref` (en même temps que Miles).
