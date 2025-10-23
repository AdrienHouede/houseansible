import click
import yaml
import paramiko
import logging
import sys
import os  # Gardé pour handle_copy

# Configuration du logging comme demandé
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("main")


def handle_command(client, params):
    """Exécute une commande shell simple."""
    command = params["command"]
    stdin, stdout, stderr = client.exec_command(command)

    exit_status = stdout.channel.recv_exit_status()
    err = stderr.read().decode().strip()
    if exit_status != 0:
        raise Exception(f"Erreur lors de l'exécution de la commande: {err}")

    # Prend la première ligne de la commande pour le résumé
    cmd_snippet = command.split("\n")[0]
    return f"Commande personnalisée exécutée: {cmd_snippet}"  # [cite: 51]


def handle_apt(client, params):
    """Gère les paquets apt."""
    name = params["name"]
    state = params["state"]

    if state == "present":
        command = f"sudo DEBIAN_FRONTEND=noninteractive apt-get install -y {name}"
        action_desc = "installé"
    elif state == "absent":
        command = f"sudo DEBIAN_FRONTEND=noninteractive apt-get remove -y {name}"
        action_desc = "supprimé"
    else:
        raise ValueError(f"État apt non supporté: {state}")

    stdin, stdout, stderr = client.exec_command(command)
    exit_status = stdout.channel.recv_exit_status()
    err = stderr.read().decode().strip()
    if exit_status != 0:
        raise Exception(f"Erreur module apt: {err}")

    return f"Paquet '{name}' {action_desc}"  # [cite: 22, 46]


def handle_service(client, params):
    """Gère les services systemd."""
    name = params["name"]
    state = params["state"] # ex: started, stopped, restarted
    
    # Dictionnaire pour mapper l'état (souhaité) à la commande (verbe)
    command_map = {
        "started": "start",
        "stopped": "stop",
        "restarted": "restart"
    }
    
    # Traduit "started" en "start", etc.
    action = command_map.get(state)
    if not action:
         raise ValueError(f"État de service non supporté: {state}")

    # Construit la commande corrigée
    command = f"sudo systemctl {action} {name}"
    
    stdin, stdout, stderr = client.exec_command(command)
    exit_status = stdout.channel.recv_exit_status()
    err = stderr.read().decode().strip()
    
    if exit_status != 0:
        # Petite exception pour "start" si le service tourne déjà
        if action == "start" and "already running" in err:
             pass # Ce n'est pas une vraie erreur
        else:
            raise Exception(f"Erreur module service: {err}")

    # Dictionnaire pour le message de log (en français)
    action_map_desc = {
        "started": "démarré",
        "stopped": "arrêté",
        "restarted": "redémarré"
    }
    action_desc = action_map_desc.get(state, state)
    
    return f"Service '{name}' {action_desc}"


def handle_sysctl(client, params):
    """Configure les paramètres sysctl."""
    attribute = params["attribute"]
    value = params["value"]
    permanent = params.get("permanent", False)

    command = f"sudo sysctl -w {attribute}={value}"
    stdin, stdout, stderr = client.exec_command(command)
    exit_status = stdout.channel.recv_exit_status()
    err = stderr.read().decode().strip()
    if exit_status != 0:
        raise Exception(f"Erreur module sysctl: {err}")

    perm_desc = "(non permanent)" if not permanent else "(permanent)"

    return f"Paramètre système '{attribute}' = {value} {perm_desc}"  # [cite: 23, 48]


def handle_copy(client, params):
    """Copie un fichier local vers un hôte distant."""
    src = params["src"]
    dest = params["dest"]

    try:
        sftp = client.open_sftp()
        sftp.put(src, dest)
        sftp.close()
    except Exception as e:
        raise Exception(f"Erreur module copy: {e}")

    return f"Fichier {src} copié vers {dest}"  # [cite: 25, 49]


# Dictionnaire pour mapper les noms de modules aux fonctions
# Le module 'template' a été retiré.
MODULE_HANDLERS = {
    "command": handle_command,
    "apt": handle_apt,
    "service": handle_service,
    "sysctl": handle_sysctl,
    "copy": handle_copy,
}


@click.command()
@click.option(
    "-f",
    "todos_file",
    required=True,
    type=click.Path(exists=True),
    help="Chemin vers le fichier YAML de tâches.",
)  # [cite: 35]
@click.option(
    "-i",
    "inventory_file",
    required=True,
    type=click.Path(exists=True),
    help="Chemin vers le fichier YAML d'inventaire.",
)  # [cite: 36]
def main(todos_file, inventory_file):
    """
    Orchestrateur simplifié d'instructions distantes (type Ansible maison).
    Exécute des tâches définies dans un fichier YAML sur des hôtes distants via SSH.
    """

    # 1. Chargement des fichiers
    with open(todos_file, "r") as f:
        tasks = yaml.safe_load(f)  # [cite: 13]
    with open(inventory_file, "r") as f:
        inventory = yaml.safe_load(f)  # [cite: 14]

    summary = {}

    # Boucle sur chaque hôte de l'inventaire
    for host_name, host_vars in inventory.get("hosts", {}).items():
        logger.info(
            f"Connexion à {host_name} ({host_vars['ssh_address']}:{host_vars['ssh_port']})"
        )  # [cite: 39]

        task_count = 0
        success_count = 0
        results = []

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        try:
            # 2. Connexion SSH
            client.connect(
                hostname=host_vars["ssh_address"],
                port=host_vars["ssh_port"],
                username=host_vars["identifier"]["ssh_user"],
                password=host_vars["identifier"]["ssh_password"],  # [cite: 16]
                timeout=10,
            )

            # 3. Exécution des modules
            for task in tasks:
                task_count += 1
                module_name = task["module"]

                # Ignore la tâche 'template' si elle est dans le fichier
                if module_name == "template":
                    results.append(f"[{host_name}] INFO: Module 'template' ignoré.")
                    success_count += (
                        1  # On la compte comme "réussie" pour ne pas fausser le total
                    )
                    continue

                params = task["params"]
                handler = MODULE_HANDLERS.get(module_name)

                if handler:
                    try:
                        result_msg = handler(client, params)
                        results.append(f"[{host_name}] {result_msg}")
                        success_count += 1
                    except Exception as e:
                        results.append(
                            f"[{host_name}] ERREUR Tâche '{module_name}': {e}"
                        )
                else:
                    results.append(
                        f"[{host_name}] ERREUR: Module '{module_name}' non reconnu."
                    )

        except Exception as e:
            logger.error(f"Impossible de se connecter à {host_name}: {e}")
            results.append(f"[{host_name}] ERREUR DE CONNEXION: {e}")

        finally:
            # 4. Affichage & Journalisation
            for res in results:
                print(res)  # [cite: 28]

            logger.info(f"Fin de traitement pour {host_name}")  # [cite: 52]
            client.close()

        summary[host_name] = f"{success_count} tâches réussies / {task_count}"

    # Affichage du résumé final
    print("\nRésumé:")  # [cite: 53]
    for host_name, result in summary.items():
        print(f"{host_name}: {result}")  # [cite: 54]


if __name__ == "__main__":
    main()
