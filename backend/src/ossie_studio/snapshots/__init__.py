"""Clichés d'un diagramme exposés sur un site tiers (epic be2785a7, ticket 713ea657).

Un cliché est une image (PNG ou SVG) d'une zone cadrée d'un diagramme, servie sans compte
par un lien qui porte son GUID. Ce paquet en tient le socle commun à tous les genres :

- `frame` : le cadre (taille, centre, zoom) et les valeurs faciles à changer (tailles
  proposées, facteur de l'image) ;
- `image` : le contrôle de l'image reçue du navigateur, à qui le serveur ne fait pas
  confiance ;
- `genres` : les genres de diagramme exposables, leurs fichiers et l'empreinte de leur
  contenu ;
- `pointers` : les GUID tenus dans Git, dans le `<document>.extend.yaml` ;
- `store` : les images et leur index, sur un volume dédié hors Git.
"""
