# MOOC users admission rule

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
# Mooc: https://www.fun-mooc.fr/courses/course-v1:inria+41020+session01/about
my $fun_group = "fun-mooc";
# Labs: https://labs.iot-lab.info/
my $labs_group = "labs";
my $user_in_group = false;
# 2 hours + 8 min walltime = 7680 seconds
my $max_walltime = 7680;
my @states = ("Running", "Launching", "toLaunch", "Waiting");
my $job_walltime;
my @sites = ();

system("id -Gn $user | egrep -i '$fun_group|$labs_group' >/dev/null");
if ($? == 0){
    $user_in_group = true;
}

if ($user_in_group) {

    ############### check job with reservation ###############
    if ($reservationField ne "None") {
        die("[ADMISSION RULE] experiment submission with the reservation mode is prohibited\n");
    }

    ############### check number of jobs ###############
    my $jobs_user = OAR::IO::get_jobs_in_states_for_user($dbh, \@states, $user);
    if (scalar @{$jobs_user} > 0) {
        die("[ADMISSION RULE] only one experiment at a time allowed\n");
    }

    my $nb_resources=0;
    foreach my $mold (@{$ref_resource_list}) {
        ############### check job duration ###############
        if (defined($mold->[1])) {
            $job_walltime = $mold->[1];
            if ($max_walltime < $job_walltime) {
                die("[ADMISSION RULE] experiment duration must not exceed two hours\n");
            }
        }

        ############### check job submission ###############
        foreach my $r (@{$mold->[0]}) {
            ############### check physical submission ###############
            # (network_address in ('m3-1.site1.example.org', 'a8-1.site1.example.org'
            if ($r->{property} =~ /[a-z0-9-]*-\d+\.[a-z0-9]+\./) {
                die("[ADMISSION RULE] only experiment submission by properties is allowed\n");
            }
            ############### check logical submission ###############
            # (site='site1' AND archi='a8:at86rf231' AND mobile='0') AND type = 'default'
            if ($r->{property} =~ /archi=\'([a-z0-9-:]*)\'/) {
                if ($r->{property} =~ /site=\'([a-z]*)\'/) {
                    push(@sites, $1);
                }
            }
            foreach my $resource (@{$r->{resources}}) {
                 if ($resource->{resource} eq "network_address") {
                     $nb_resources+=$resource->{value};
                 }
            }
        }
    }

    ############### check number of resources ###############
    if ($nb_resources > 3) {
        die("[ADMISSION RULE] experiment number of nodes must not exceed three\n");
    }

    ############### check site ###############
    # array with unique values
    my @sites = do { my %seen; grep { !$seen{$_}++ } @sites };
    if (scalar @sites > 1) {
        die("[ADMISSION RULE] experiment on more than one site is not allowed\n");
    }
}
