# scout clipper

The Firefox add-on for scout. Click its button on a job posting, and scout saves it.

## Install
1. Set up scout first: see scout's [README](../README.md).
2. In Firefox, open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on…** and choose `manifest.json` in this folder.

Firefox forgets the add-on when it restarts, so repeat step 2 then.

## Use
Open a job posting and click the button. A notice tells you the result:

| | |
|---|---|
| ✓ | saved |
| = | already saved |
| × | not saved as a posting; the notice says why |
| ! | something went wrong; the notice says what |

## Settings
Only if you changed scout's port in `config.json`: set the same port on the add-on's options page.

The add-on reads a page only when you click, and sends it only to scout on your own computer.
