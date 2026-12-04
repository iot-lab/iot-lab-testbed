"""
    Module providing IoT-LAB resources migration class 
    from Fabric CSV resources to Ansible YAML hostvars 
"""

import csv
import os
import sys

import yaml


class IotlabSiteResourcesParser():
    """ 
        IotlabSiteResourcesParser

        Convert IoT-LAB resources from Fabric CSV to Ansible hostvars YAML 
    """

    def __init__(self, site_resources_dir: str, ansible_cfg: str, domain: str):
        """ Constructor """
        self.domain = domain
        self.site_resources_dir = site_resources_dir
        self.site_name = os.path.basename(site_resources_dir)
        self.ansible_hosts_dir = ansible_cfg + "/hosts/resources/" + self.site_name
        self.inventory = {}
        self.site_nodes_inventory = {}
        self.init_inventory()

    def init_inventory(self):
        """ Initialize the site nodes inventory """
        if not os.path.exists(self.ansible_hosts_dir):
            os.makedirs(self.ansible_hosts_dir)
        self.inventory[self.site_name] = {}
        self.inventory[self.site_name]['children'] = {}
        group_name = f"{self.site_name}_nodes"
        self.inventory[self.site_name]['children'][group_name] = {}
        self.inventory[self.site_name]['children'][group_name]['children'] = {}
        self.site_nodes_inventory = self.inventory[self.site_name]\
                ['children'][group_name]['children']
        # Register the site group into the global 'nodes' group so that no
        # central aggregate file (with its load order constraint) is needed.
        self.inventory['nodes'] = {'children': {group_name: None}}

    def get_site_resources_files(self):
        """ Get all resources from site dir (m3, a8, custom, etc) """
        resources_files = []
        print(self.site_resources_dir)
        files = [os.path.join(self.site_resources_dir, f)
                 for f in os.listdir(self.site_resources_dir)
                 if os.path.isfile(os.path.join(self.site_resources_dir, f)) and ".csv" in f]
        for f in files:
            resources_files.append(f)
        # test if we are in a dev environment and if ci resources are available
        if '/dev/' in self.site_resources_dir:
            ci_resources_dir = self.site_resources_dir.replace('/dev/', '/ci/')
            if os.path.exists(ci_resources_dir):
                ci_files = [os.path.join(ci_resources_dir, f)
                        for f in os.listdir(ci_resources_dir)
                        if os.path.isfile(os.path.join(ci_resources_dir, f)) and ".csv" in f]
                for f in ci_files:
                    resources_files.append(f)
        return resources_files

    def decomment(self, csvfile):
        """ Remove comments from csv file """
        for row in csvfile:
            raw = row.split('#')[0].strip()
            if raw: yield raw

    def parse_resources_file(self, file_name):
        """ Parse an IoT-LAB csv resources file """
        with open(file_name, newline='', encoding="utf-8") as csvfile:
            resources_reader = csv.DictReader(self.decomment(csvfile), delimiter=',', quotechar='"')
            for node in resources_reader:
                if node['node_id'] != '':
                    self.parse_resource_node(node)

    def parse_resource_node(self, node):
        """ Parser dispatcher per archi """
        if node['archi'] == 'wsn430:cc1101':
            pass
        elif node['archi'] == 'm3:at86rf231':
            self.build_node('m3', node)
        elif node['archi'] == 'a8:at86rf231':
            self.build_node('a8', node)
        elif node['archi'] == 'node-a8:at86rf231':
            self.build_node('node_a8', node)
        elif node['archi'] == 'node-rpi3:at86rf233':
            self.build_node('node_rpi3', node)
        else:
            self.build_node('custom', node)

    def get_node_fqdn(self, prefix, node):
        """ build node fqdn """
        _id = prefix + node['node_id']
        suffix = "." + self.site_name + "." + self.domain
        fqdn = _id + suffix
        return fqdn

    def get_node_properties(self, row):
        """ Generate node properties """
        properties = {}
        properties['node_properties'] = row
        return properties

    def init_group(self, group_name):
        """ Initialize a group in the site nodes inventory """
        if group_name not in self.site_nodes_inventory:
            self.site_nodes_inventory[group_name] = {}
            self.site_nodes_inventory[group_name]['hosts'] = {}

    def build_node(self, group_suffix, node):
        """ Build a node object and add it to the inventory """
        properties = self.get_node_properties(node)
        print(f"Check node {node['node_id']} for group {group_suffix}")
        print(f"Node properties: {properties['node_properties']}")
        if 'active' in properties['node_properties'] and \
                properties['node_properties']['active'] == 'NO':
            print (f"Node {node['node_id']} is not active, skipping ...")
        else:
            print (f"Node {node['node_id']} is active, adding to inventory ...")
            if 'active' in properties['node_properties'] and \
                properties['node_properties']['active'] is None :
                properties['node_properties']['active'] = ''
            fqdn = self.get_node_fqdn(group_suffix.replace('_', '-') + '-', node)
            group_name = f"{self.site_name}_nodes_{group_suffix}"
            self.init_group(group_name)
            self.site_nodes_inventory[group_name]['hosts'][fqdn] = properties

    def write_yaml_node_properties(self, filename):
        """ Write an Ansible hosts file with node properties """
        _filename = f"{self.ansible_hosts_dir}/{filename}"
        print(self.inventory)
        with open(_filename, 'w', encoding="utf-8") as outfile:
            print(f"Writing node properties to {_filename} ...")
            yaml.dump(self.inventory, outfile, default_flow_style=False)
            print(f"Writing node properties to {_filename} ... [DONE]")

    def generate_node_alias_inventory(self):
        """ Generate an alias inventory for Ansible hosts """
        alias_inventory = {}
        alias_inventory[self.site_name] = {}
        alias_inventory[self.site_name]['children'] = {}
        group_name = f"{self.site_name}_nodes_alias"
        alias_inventory[self.site_name]['children'][group_name] = {}
        alias_inventory[self.site_name]['children'][group_name]['children'] = {}
        alias_inventory['nodes'] = {'children': {group_name: None}}
        site_custom_nodes_group = f"{self.site_name}_nodes_custom"
        for node in self.site_nodes_inventory[site_custom_nodes_group]['hosts']:
            node_prop = self.site_nodes_inventory[site_custom_nodes_group]['hosts'][node]
            short_archi = node_prop['node_properties']['archi'].split(':')[0].replace('_', '-')
            alias_group = f"{self.site_name}_nodes_{short_archi}".replace('-', '_')
            if alias_group not in alias_inventory[self.site_name]\
                    ['children'][group_name]['children']:
                alias_inventory[self.site_name]['children'][group_name]\
                        ['children'][alias_group] = {}
                alias_inventory[self.site_name]['children'][group_name]\
                        ['children'][alias_group]['hosts'] = {}
            fqdn = short_archi + '-' + node_prop['node_properties']['custom_id']\
                     + '.' + self.site_name + '.' + self.domain
            alias_inventory[self.site_name]['children'][group_name]\
                    ['children'][alias_group]['hosts'][fqdn] = {'ansible_host': node}
        return alias_inventory

    def write_yaml_node_alias(self, filename, alias_inventory):
        """ Write an Ansible hosts file with node properties """
        _filename = f"{self.ansible_hosts_dir}/{filename}"
        with open(_filename, 'w', encoding="utf-8") as outfile:
            print(f"Writing node properties to {_filename} ...")
            yaml.dump(alias_inventory, outfile, default_flow_style=False)


def main(fabric_site_resources_dir: str, ansible_cfg_dir: str, domain: str) -> None:
    """ Main function """
    print(f"Using ANSIBLE_CFG=\'{ansible_cfg_dir}\' ...")
    print(f"Convert Fabric=\'{fabric_site_resources_dir}\' ...")
    parser = IotlabSiteResourcesParser(fabric_site_resources_dir, ansible_cfg_dir, domain)
    resources_files = parser.get_site_resources_files()
    for f in resources_files:
        print(f"Parsing resources file: {f} ...")
        parser.parse_resources_file(f)

    parser.write_yaml_node_properties("nodes-properties.yml")
    if sum(['custom' in a for a in resources_files]) > 0:
        inv = parser.generate_node_alias_inventory()
        parser.write_yaml_node_alias("nodes-alias.yml", inv)
    print(f"Using ANSIBLE_CFG=\'{ansible_cfg_dir}\' ... [DONE]")

if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(f"usage: {sys.argv[0]} <fabric_site_resources_dir> "
              "<ansible_env_output_dir> <dns_domain>")
        sys.exit(1)
    main(sys.argv[1], sys.argv[2], sys.argv[3])
