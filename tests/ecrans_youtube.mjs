// E-1 (docs/ecrans.md) au navigateur : les neuf cartes à 390 et 1280 px, en clair et en sombre, et les deux
// gestes (accepter, refuser) chez Google simulé. Hors de la suite, qui n'a pas de navigateur : à la main.
//
//   python tests/hub_youtube_bouchon.py 8300
//   NODE_PATH=$(npm root -g) node tests/ecrans_youtube.mjs http://127.0.0.1:8300 /tmp/captures-e1
//
// Sortie 0 : tout tient. Sortie 1 : une ligne par écart. Les captures vont dans le dossier donné.
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");

const [base, captures] = process.argv.slice(2);
const ETATS = {
  playlists: ["Playlists ouvertes", "Vos playlists YouTube sont désormais accessibles à vos agents. Cette page peut être fermée."],
  historique: ["Historique ouvert", "Rosetta demandera votre historique chaque jour, jusqu'au 24 juin 2027. Le premier relevé peut prendre plusieurs heures. Cette page peut être fermée."],
  duree: ["Durée à revoir", "Google n'a ouvert l'accès que pour une fois. Choisir « 180 jours » la prochaine fois."],
  refus: ["Accord non donné", "Rien n'a été changé. Pour ouvrir l'accès, accepter sur la page de Google, en cochant la case si elle s'affiche."],
  expire: ["Lien expiré", "Ce lien n'est valable que dix minutes et une seule fois."],
  erreur: ["Google n'a pas répondu comme prévu", "Rien n'a été changé. Réessayer plus tard. Code : server_error."],
  "erreur-longue": ["Google n'a pas répondu comme prévu", null],
  autre: ["Accès refusé", "Ce retour n'appartient pas à la personne connectée."],
  absente: ["Configuration absente", "Le client Google de cet addon n'est pas installé : c'est à l'administrateur de le faire."],
  "sans-sso": ["Accès refusé", "Cette page passe par le SSO de la maison — pas par la porte de service."],
};
const AVEC_LIEN = ["duree", "refus", "expire"];

const ecarts = [];
const attendu = (vrai, message) => { if (!vrai) ecarts.push(message); };
const navigateur = await chromium.launch();
for (const largeur of [390, 1280]) {
  for (const theme of ["light", "dark"]) {
    const contexte = await navigateur.newContext({ viewport: { width: largeur, height: 800 }, colorScheme: theme });
    const page = await contexte.newPage();
    for (const [etat, [titre, texte]] of Object.entries(ETATS)) {
      const ou = `E-1 ${etat} ${largeur} ${theme}`;
      await page.goto(`${base}/bouchon/etats/${etat}`);
      attendu(await page.getByRole("heading", { name: titre, exact: true }).isVisible(), `${ou} : titre « ${titre} » invisible`);
      const corps = (await page.locator("p").innerText()).replace(/\s*Recommencer$/, "").trim();
      if (texte) attendu(corps === texte, `${ou} : texte « ${corps} »`);
      attendu(await page.getByRole("link", { name: "Recommencer" }).count() === (AVEC_LIEN.includes(etat) ? 1 : 0), `${ou} : lien « Recommencer »`);
      const debord = await page.evaluate(() => {
        const carte = document.querySelector(".card");
        return Math.max(document.documentElement.scrollWidth - innerWidth, carte.scrollWidth - carte.clientWidth);
      });
      attendu(debord <= 0, `${ou} : défile de côté de ${debord} px`);
      const fond = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
      attendu(fond === (theme === "dark" ? "rgb(23, 22, 20)" : "rgb(244, 241, 234)"), `${ou} : fond ${fond}`);
      await page.screenshot({ path: `${captures}/${etat}-${largeur}-${theme}.png` });
    }
    // Les deux gestes, par les vraies routes de l'addon.
    await page.goto(`${base}/bouchon/qui/camille`);
    for (const [geste, titre, code] of [["Accepter", "Playlists ouvertes", 200], ["Refuser", "Accord non donné", 400]]) {
      await page.goto(`${base}/youtube/enroll`);
      const [reponse] = await Promise.all([
        page.waitForResponse((r) => r.url().includes("/youtube/callback")),
        page.getByRole("link", { name: geste, exact: true }).click(),
      ]);
      attendu(reponse.status() === code, `E-1 ${geste} ${largeur} ${theme} : HTTP ${reponse.status()}`);
      await page.getByRole("heading", { name: titre }).waitFor();
      await page.screenshot({ path: `${captures}/geste-${geste}-${largeur}-${theme}.png` });
    }
    await contexte.close();
  }
}
await navigateur.close();
console.log(ecarts.length ? ecarts.join("\n") : "E-1 : aucun écart");
process.exit(ecarts.length ? 1 : 0);
