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
    in {
      packages.${system} = { inherit blender; default = blender; };
      devShells.${system}.default = pkgs.mkShellNoCC {
        packages = [ blender pkgs.python3 ];
        SPINDLE_BLENDER_VERSION = blender.version;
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
        # Headless build, Godot glTF export and re-import of the synthetic scene.
        roundtrip = pkgs.runCommand "spindle-roundtrip" { nativeBuildInputs = [ blender ]; } ''
          cp -r ${root}/spindle ${root}/tests .
          chmod -R u+w .
          export HOME=$TMPDIR
          blender -b --factory-startup --python-exit-code 1 -P tests/blender_roundtrip.py -- $TMPDIR/out
          touch $out
        '';
        # Read-back checks, control groups, sidebar operators and the placement editor.
        tools = pkgs.runCommand "spindle-tools" { nativeBuildInputs = [ blender ]; } ''
          cp -r ${root}/spindle ${root}/tests .
          chmod -R u+w .
          export HOME=$TMPDIR
          blender -b --factory-startup --python-exit-code 1 -P tests/blender_tools.py -- $TMPDIR/out
          touch $out
        '';
      };
    };
}
