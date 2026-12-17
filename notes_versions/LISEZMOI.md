# Textes des versions

Un fichier par version, nommé comme elle : `v1.2.md`, `v1.3.md`…
La première ligne (`# Titre`) devient le titre de la version, le reste son texte.
Les empreintes SHA-256 des modèles sont ajoutées à la fin automatiquement.

Pour publier : onglet **Actions** > **Publier une version** > **Run workflow**, taper le numéro (`v1.2`).
L'action crée la version sur le dernier état de `main` et y joint les modèles de la version indiquée dans
`MODELES` (`.github/workflows/publier_version.yml`), après avoir vérifié leurs empreintes.
Sans fichier de texte, GitHub écrit la liste des changements depuis la version précédente.
