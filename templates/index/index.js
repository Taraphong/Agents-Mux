// The version query only makes the URL distinct from the copies browsers
// cached before nested assets revalidated; the server keeps these no-cache
// because the value is not the file's mtime.
import { bootPage } from "./modules/bootstrap-page.js?v=12";

bootPage();
