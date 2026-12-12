{
  stdenv,
  lib,
  makeWrapper,
  pythonEnv,
}:

# The app is a plain script plus templates and static files, not a Python
# package, so it ships as copied source with a wrapper that runs it on the
# Python environment from the flake.
stdenv.mkDerivation {
  pname = "bias-reader";
  version = "1.0.0";

  # cleanSource drops .git and editor droppings; the filter keeps your .env
  # (with the API key in it), virtualenvs and the local annotation cache out
  # of the Nix store.
  src = lib.cleanSourceWith {
    src = lib.cleanSource ./.;
    filter =
      path: type:
      let
        base = baseNameOf path;
      in
      !(type == "directory" && (base == "venv" || base == "__pycache__" || base == "cache"))
      && base != ".env";
  };

  nativeBuildInputs = [ makeWrapper ];
  buildInputs = [ pythonEnv ];

  dontConfigure = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall

    share=$out/share/bias-reader
    mkdir -p $share $out/bin
    cp -r app.py cache.py templates static $share/

    makeWrapper ${pythonEnv}/bin/python $out/bin/bias-reader \
      --add-flags "$share/app.py"

    runHook postInstall
  '';

  meta = {
    description = "Annotated reading of news articles: flags biased language via the Thaura API";
    mainProgram = "bias-reader";
  };
}
