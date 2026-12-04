# Monkey stress tests admission rule: only users in FUN or
# admin group are allowed to submit experiments

# uncomment these lines if you want to debug 
#open(OUTPUT, '>>/var/lib/oar/output.txt') or die "Couldn't open file";
#print OUTPUT YAML::Dump($ref_resource_list);
#close(OUTPUT);

# Add rule:  oaradmissionrules -n -r /etc/oar/<rule_name>.pl -P 100
# View rule: oaradmissionrules -s <rule_id> -f
# Edit rule: oaradmissionrules -m <rule_id> -e
# De/Activate rule: oaradmissionrules -m <rule_id> --<disabled|enabled>
# Delete rule: oaradmissionrules -d <rule_id>

use constant false => 0;
use constant true  => 1;
my $admin_group = "admin";
my $fun_mooc_group = "fun-mooc";
my $monkey_test_group = "monkey-test";
my $authorized_user = false;

system("id -Gn $user | egrep -i '$fun_mooc_group|$monkey_test_group|$admin_group' >/dev/null");

if ($? == 0){
    $authorized_user = true;
}

if (!$authorized_user) {
    die("[ADMISSION RULE] Testbed experiment submission is closed.\n");
}

