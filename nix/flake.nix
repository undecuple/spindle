{
  description = "Spindle: pinned Blender for development, tests and headless exports";

  # flake.lock pins the same nixpkgs revision as godot-port-tools (151fa4e8), so both repos share one toolchain.
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      blender = pkgs.blender;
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
      # Every headless Blender suite, tests/blender_<name>.py, is its own check "<name>": the core round trip
      # (roundtrip), the shared tools (tools) and each title's readers (for example rc). A new suite is picked up
      # without editing this file.
      suiteFiles = lib.filter (name: lib.hasPrefix "blender_" name && lib.hasSuffix ".py" name)
        (builtins.attrNames (builtins.readDir (root + "/tests")));
      suiteName = file: lib.removeSuffix ".py" (lib.removePrefix "blender_" file);
      suites = lib.listToAttrs (map (file: {
        name = suiteName file;
        value = pkgs.runCommand "spindle-${suiteName file}" { nativeBuildInputs = [ blender pkgs.nodejs ]; } ''
          cp -r ${root}/spindle ${root}/tests .
          chmod -R u+w .
          export HOME=$TMPDIR
          mkdir -p $TMPDIR/out
          blender -b --factory-startup --python-exit-code 1 -P tests/${file} -- $TMPDIR/out
          # Suites that export glTF must export valid glTF; a suite that writes none is fine.
          if [ -n "$(find $TMPDIR/out -path '*/refusals' -prune -o \( -name '*.glb' -o -name '*.gltf' \) -print -quit)" ]; then
            node tests/gltf_validate.js ${gltfValidator} $TMPDIR/out
          fi
          touch $out
        '';
      }) suiteFiles);
    in {
      packages.${system} = { inherit blender; gltf-validator = gltfValidator; default = blender; };
      devShells.${system}.default = pkgs.mkShellNoCC {
        packages = [ blender pkgs.python3 pkgs.nodejs ];
        SPINDLE_BLENDER_VERSION = blender.version;
        SPINDLE_GLTF_VALIDATOR = gltfValidator;
      };
      checks.${system} = {
        # Schema, registry, tools and credits tests: no Blender needed. The whole tree is copied, so the credits
        # check sees every file's header and CREDITS.md.
        core = pkgs.runCommand "spindle-core-tests" { nativeBuildInputs = [ pkgs.python3 ]; } ''
          cp -r ${root}/. .
          chmod -R u+w .
          python3 -W error::ResourceWarning -m unittest discover -s tests
          touch $out
        '';
      } // suites;
    };
}
