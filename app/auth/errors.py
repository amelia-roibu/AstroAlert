# erorile de autentificare; fara FastAPI, traduse in raspunsuri HTTP in dependencies.py
# mesajele sunt texte fixe: ajung in loguri, deci nu includ token-ul sau valori din el


class TokenRejectedError(Exception):
    # token-ul nu este acceptat (401)
    pass


class KeysUnavailableError(Exception):
    # cheile publice nu pot fi obtinute, deci token-ul nu poate fi verificat (503)
    pass
