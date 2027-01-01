// E-1 et E-2 (docs/ecrans.md) au navigateur : les cinq états de l'essai, son parcours entier (plus d'une minute),
// les neuf cartes à 390 et 1280 px, en clair et en sombre, et les deux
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
  absente: ["Configuration absente", "Le client Google de la maison n'est pas installé : c'est à l'administrateur de le faire."],
  "sans-sso": ["Accès refusé", "Cette page passe par le SSO de la maison — pas par la porte de service."],
};
const AVEC_LIEN = ["duree", "refus", "expire"];

// E-2 : état -> titre, texte (sans le lien), lien.
const E2 = {
  "essai-aucun": ["Essai de l'historique", /^Un essai dira si Google accepte d'ouvrir votre historique YouTube à Rosetta\. Sur la page de Google, cocher l'historique et choisir une durée, pas « une seule fois »\.$/, "Commencer l'essai"],
  "essai-cours": ["Export en préparation", /^Google prépare l'export depuis \d\d:\d\d\. Cela peut prendre plusieurs heures\. Cette page peut être fermée et rouverte plus tard, elle se relit toute seule toutes les cinq minutes\.$/, null],
  "essai-ouvert": ["Accès ouvert", /^Export prêt, au plus 2 h 05 après la demande\.\nFormat : [\s\S]*Visionnages estimés : /, null],
  "essai-refuse": ["Accès refusé par Google", /^Mots de Google : admin_policy_enforced — /, "Recommencer l'essai"],
  "essai-sans-verdict": ["Sans verdict", /^Mots de Google : [^\n]*\nLa « Data Portability API » n'est pas activée dans le projet Google : l'activer, puis recommencer\.$/, "Recommencer l'essai"],
};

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
    for (const [etat, [titre, texte, lien]] of Object.entries(E2)) {
      const ou = `E-2 ${etat} ${largeur} ${theme}`;
      await page.goto(`${base}/bouchon/etats/${etat}`);
      attendu(await page.getByRole("heading", { name: titre, exact: true }).isVisible(), `${ou} : titre « ${titre} » invisible`);
      let corps = (await page.locator("p").innerText()).trim();
      if (lien) corps = corps.replace(lien, "").trim();
      attendu(texte.test(corps), `${ou} : texte « ${corps} »`);
      attendu(await page.getByRole("link").count() === (lien ? 1 : 0), `${ou} : nombre de liens`);
      if (lien) attendu(await page.getByRole("link", { name: lien, exact: true }).getAttribute("href") === `${base}/youtube/history/enroll`, `${ou} : adresse du lien`);
      const debord = await page.evaluate(() => {
        const carte = document.querySelector(".card");
        return Math.max(document.documentElement.scrollWidth - innerWidth, carte.scrollWidth - carte.clientWidth);
      });
      attendu(debord <= 0, `${ou} : défile de côté de ${debord} px`);
      const fond = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
      attendu(fond === (theme === "dark" ? "rgb(23, 22, 20)" : "rgb(244, 241, 234)"), `${ou} : fond ${fond}`);
      await page.screenshot({ path: `${captures}/${etat}-${largeur}-${theme}.png`, fullPage: true });
    }
    // Les deux gestes, par les vraies routes de l'addon.
    await page.goto(`${base}/bouchon/qui/camille`);
    for (const [geste, titre, code] of [["Accepter", "Playlists ouvertes", 200], ["Refuser", "Accord non donné", 400]]) {
      await page.goto(`${base}/youtube/enroll`);
      const [reponse] = await Promise.all([
        page.waitForResponse((r) => r.url().includes("/google/callback")),
        page.getByRole("link", { name: geste, exact: true }).click(),
      ]);
      attendu(reponse.status() === code, `E-1 ${geste} ${largeur} ${theme} : HTTP ${reponse.status()}`);
      await page.getByRole("heading", { name: titre }).waitFor();
      await page.screenshot({ path: `${captures}/geste-${geste}-${largeur}-${theme}.png` });
    }
    await contexte.close();
  }
}
// Le parcours d'essai en entier : Camille accepte et attend l'export (une minute), Dominique est bloqué.
{
  const contexte = await navigateur.newContext({ viewport: { width: 390, height: 800 } });
  const page = await contexte.newPage();
  const essai = async (qui, reponse) => {
    await page.goto(`${base}/bouchon/qui/${qui}`);
    await page.goto(`${base}/youtube/history`);
    await page.getByRole("link", { name: "Commencer l'essai", exact: true }).click();
    await Promise.all([
      page.waitForURL(`${base}/youtube/history`),
      page.getByRole("link", { name: reponse, exact: true }).click(),
    ]);
  };
  const vu = async (titre, capture) => {
    const visible = await page.getByRole("heading", { name: titre, exact: true }).isVisible();
    attendu(visible, `parcours ${capture} : « ${titre} » attendu, « ${await page.locator("h2").innerText()} » vu`);
    await page.screenshot({ path: `${captures}/parcours-${capture}.png`, fullPage: true });
  };
  await essai("dominique", "application bloquée par Google");
  await vu("Accès refusé par Google", "bloque");
  await essai("camille", "Accepter");
  await vu("Export en préparation", "cours");
  await page.waitForTimeout(65_000); // le délai du Google simulé, pas une attente de l'écran
  await page.reload();
  await vu("Accès ouvert", "ouvert");
  await contexte.close();
}
await navigateur.close();
console.log(ecarts.length ? ecarts.join("\n") : "E-1 et E-2 : aucun écart");
process.exit(ecarts.length ? 1 : 0);
