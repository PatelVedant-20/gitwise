// Builds app/icon.png and app/apple-icon.png from public/logo.png. Run: pnpm run icons
import { fileURLToPath } from "node:url";
import sharp from "sharp";

const BACKGROUND = "#F6F4EF";
const PADDING = 0.12;
const path = (relative) => fileURLToPath(new URL(relative, import.meta.url));
const LOGO = path("../public/logo.png");

/** The cat centred on a solid page-coloured square, so it reads on light and dark tabs. */
async function makeIcon(size, cornerRadius, output) {
  const inner = Math.round(size * (1 - 2 * PADDING));
  const cat = await sharp(LOGO)
    .resize(inner, inner, { fit: "contain" })
    .png()
    .toBuffer();
  const mask = Buffer.from(
    `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}"><rect width="${size}" height="${size}" rx="${cornerRadius}" fill="#fff"/></svg>`,
  );
  await sharp({
    create: { width: size, height: size, channels: 4, background: BACKGROUND },
  })
    .composite([{ input: cat, gravity: "center" }])
    .composite([{ input: mask, blend: "dest-in" }])
    .png()
    .toFile(path(output));
}

await makeIcon(32, 6, "../app/icon.png");
// iOS rounds its own corners.
await makeIcon(180, 0, "../app/apple-icon.png");
