{
  description = "Bias Reader: paste an article link, get it back annotated for biased language";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
      pkgsFor = system: nixpkgs.legacyPackages.${system};

      # The Python environment with every runtime dependency.
      pythonEnvFor =
        pkgs:
        pkgs.python3.withPackages (
          ps: with ps; [
            flask
            requests
            beautifulsoup4
            trafilatura
            openai
            python-dotenv
          ]
        );
    in
    {
      packages = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
        in
        rec {
          bias-reader = pkgs.callPackage ./package.nix {
            pythonEnv = pythonEnvFor pkgs;
          };
          default = bias-reader;
        }
      );

      devShells = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
        in
        {
          default = pkgs.mkShell {
            packages = [ (pythonEnvFor pkgs) ];
            shellHook = ''
              echo "Bias Reader dev shell"
              echo "  python app.py          run the dev server (debug on)"
              echo "  Needs THAURA_API_KEY: export it, or put it in .env next to app.py."
            '';
          };
        }
      );

      apps = forAllSystems (system: {
        default = {
          type = "app";
          program = "${self.packages.${system}.default}/bin/bias-reader";
        };
      });
    };
}
