{
  description = "Spindle: pinned Blender for development, tests and headless exports";

  # flake.lock pins the same nixpkgs revision as godot-port-tools (151fa4e8), so both repos share one toolchain.
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      blender = pkgs.blender;
      # Godot 4.7, test-only: the inventory's godot-import step imports the exported scenes headless and checks what
      # Godot made of them. The same nixpkgs pin as godot-port-tools, so the ports build with this Godot too.
      godot = pkgs.godot_4;
      root = ../.;
      lib = nixpkgs.lib;
      # The Khronos glTF validator (Apache-2.0), test-only: every suite's exported .glb and .gltf must pass it.
      # Pinned as the npm package's tarball (it has no dependencies) and never shipped. See CREDITS.md.
      gltfValidator = pkgs.runCommand "gltf-validator-2.0.0-dev.3.10" {
        src = pkgs.fetchurl {
          url = "https://registry.npmjs.org/gltf-validator/-/gltf-validator-2.0.0-dev.3.10.tgz";
          hash = "sha512-odJ4k0tRkGXiDGn78yDBg+fBbAIvBnXxh3RwAta0emSxGtyagFE8B4xELB1oYe3S5RD8Ci3uZAsZaascH2LAEQ==";
        };
      } ''
        mkdir -p $out
        tar -xzf $src -C $out --strip-components=1
      '';
      # The checks come from the test inventory, tests/suites.json, which tests/run.py and tests/run.sh read too
      # (through tests/suites.py; tests/test_suites.py fails when they differ). Every headless Blender suite,
      # tests/blender_<name>.py, is its own check "<name>": the core round trip (roundtrip), the shared tools (tools)
      # and each title's readers (for example rc). Each script the inventory lists is a check of its own name
      # (kz3-cli, godot-import) when the build sandbox has what it needs. A new suite is picked up without editing this file.
      inventory = builtins.fromJSON (builtins.readFile (root + "/tests/suites.json"));
      rule = inventory.blender;
      suiteFiles = lib.filter (name: lib.hasPrefix rule.prefix name && lib.hasSuffix rule.suffix name)
        (builtins.attrNames (lib.filterAttrs (_: type: type == "regular") (builtins.readDir (root + "/tests"))));
      suiteName = file: lib.removeSuffix rule.suffix (lib.removePrefix rule.prefix file);
      # Suites and scripts that export glTF must export valid glTF; one that writes none is fine.
      validate = ''
          if [ -n "$(find $TMPDIR/out -path '*/refusals' -prune -o \( -name '*.glb' -o -name '*.gltf' \) -print -quit)" ]; then
            node tests/gltf_validate.js ${gltfValidator} $TMPDIR/out
          fi
      '';
      suites = lib.listToAttrs (map (file: {
        name = suiteName file;
        value = pkgs.runCommand "spindle-${suiteName file}" { nativeBuildInputs = [ blender pkgs.nodejs ]; } ''
          cp -r ${root}/spindle ${root}/tests .
          chmod -R u+w .
          export HOME=$TMPDIR
          mkdir -p $TMPDIR/out
          blender -b --factory-startup --python-exit-code 1 -P tests/${file} -- $TMPDIR/out
          ${validate}
          touch $out
        '';
      }) suiteFiles);
      inSandbox = script: lib.all (need: builtins.elem need inventory.sandbox) script.needs;
      scripts = lib.listToAttrs (map (script: {
        name = script.name;
        value = pkgs.runCommand "spindle-${script.name}"
          { nativeBuildInputs = [ blender pkgs.bash pkgs.python3 pkgs.nodejs godot ]; } ''
          cp -r ${root}/spindle ${root}/tests .
          chmod -R u+w .
          export HOME=$TMPDIR
          mkdir -p $TMPDIR/out
          ${if lib.hasSuffix ".sh" script.file then "bash" else "python3"} tests/${script.file} $TMPDIR/out
          ${validate}
          touch $out
        '';
      }) (lib.filter inSandbox inventory.scripts));
      checks = {
        # Schema, registry, tools, credits and inventory tests: no Blender needed. The whole tree is copied, so the
        # credits check sees every file's header and CREDITS.md; test_suites.py checks this flake's check names
        # against the inventory. Godot is here for the one unit test that runs the real Godot, with decoy home folders.
        core = pkgs.runCommand "spindle-core-tests" {
          nativeBuildInputs = [ pkgs.python3 pkgs.bash godot ];
          SPINDLE_FLAKE_CHECKS = builtins.toJSON (builtins.attrNames checks);
        } ''
          cp -r ${root}/. .
          chmod -R u+w .
          python3 -W error::ResourceWarning -m unittest discover -s tests
          touch $out
        '';
      } // suites // scripts;
    in {
      packages.${system} = { inherit blender godot; gltf-validator = gltfValidator; default = blender; };
      devShells.${system}.default = pkgs.mkShellNoCC {
        packages = [ blender pkgs.python3 pkgs.nodejs godot ];
        SPINDLE_BLENDER_VERSION = blender.version;
        SPINDLE_GLTF_VALIDATOR = gltfValidator;
      };
      checks.${system} = checks;
    };
}
